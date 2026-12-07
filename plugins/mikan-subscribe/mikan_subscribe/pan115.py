"""115 网盘直投：解析 115:// 链接、秒传（上传初始化）与磁力离线任务。

支持两种投递方式：

- ``115://文件名|大小|SHA1|...``：115 的「秒传」凭证，服务器上已有同 SHA1 文件时
  可以直接挂进网盘，不用下载；
- ``magnet:?xt=urn:btih:...``：交给 115 的离线下载（云下载）任务。

本模块只做协议与解析，不依赖宿主或插件的其他状态：

- 链接解析是纯函数，离线测试直接调用；
- ``Pan115Client`` 用插件设置里单独的 115 Cookie（UID / CID / SEID / KID）发请求。
  宿主没有暴露「按 SHA1 秒传」或「提交磁力离线」的 operation，宿主自己的上传
  实现也要求本地文件先算指纹，所以这里直接调 115 的网页接口。

接口口径（已核对宿主 cloud-115 插件 0.1.0-beta.3 与公开实现）：

- 秒传：``POST https://uplb.115.com/4.0/initupload.php``，参数经 AES-128-CBC 加密，
  ``status=2`` 表示秒传成功并返回 pickcode；
- 磁力：``GET https://115.com/web/lixian/?ct=lixian&ac=add_task_url&url=<magnet>``，
  带 ``wp_path_id`` 指定保存目录。提交成功只回 ``{"state":true,"errno":0}``，没有 task_id；
  重复提交回 ``{"state":false,"errno":0,"errcode":10008,"error_msg":"任务已存在…"}``，
  所以提交后按 info_hash 查一次 ``ac=task_lists`` 把真实 task_id / file_id / pick_code /
  status 回填（任务列表分页，第一页不一定有）。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import posixpath
import re
from dataclasses import dataclass
from email.utils import formatdate
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import quote, unquote, urlparse

import httpx

from .crypto115 import decrypt_response, make_upload_payload

#: 与 115 客户端一致的上传接口版本号（token 计算里要用）
APP_VERSION = "36.2.28"
UPLOAD_UA = (
    f"Mozilla/5.0 115disk/{APP_VERSION} 115Browser/{APP_VERSION} "
    f"115wangpan_android/{APP_VERSION}"
)
WEB_UA = "Mozilla/5.0"
#: 115 登录态只需要这四项
COOKIE_KEYS = ("UID", "CID", "SEID", "KID")
#: 登录失效的错误码
AUTH_ERRNOS = frozenset({99, 911, 990001, 40101009, 40101010, 40101017, 40101032})
#: 限流 / 风控
RATE_ERRNOS = frozenset({590075, 990005, 990009, 990019, 40110000})
#: 一条 115:// 链接最长多少字符（防页面里粘了异常长串）
LINK_MAX = 2000
#: 文件名最长多少字符
NAME_MAX = 200
#: 115 离线任务「已存在」的错误码。语义是成功：这次要的资源本来就在任务列表里。
OFFLINE_EXISTS_ERRCODE = 10008
#: 查离线任务列表最多翻几页（每页 30 条；任务多时目标可能在后面几页）
TASK_PAGES_MAX = 5
#: 网页版文件接口（建目录 / 列目录 / 上传）
WEBAPI = "https://webapi.115.com"
#: 上传 OSS 接入点与临时密钥（115 网页上传用）
UPLOAD_INFO_URL = "https://uplb.115.com/3.0/getuploadinfo.php"
#: OSS 桶的默认接入点（getuploadinfo 不给时用）
OSS_DEFAULT_ENDPOINT = "oss-cn-shenzhen.aliyuncs.com"
#: 列目录一页最多取多少条
LIST_LIMIT = 200
#: 小文件（NFO / 封面）上传大小上限；超过就不传，避免把订阅流程拖死
PUT_FILE_MAX = 16 * 1024 * 1024

_115_START = re.compile(r"115://", re.IGNORECASE)
_SHA1 = re.compile(r"^[0-9A-Fa-f]{40}$")
_DIGITS = re.compile(r"^\d+$")
_LINK_STOP = re.compile(r"115://|[\r\n\"'<>]", re.IGNORECASE)
_BTIH = re.compile(r"xt=urn:btih:([0-9A-Za-z]+)", re.IGNORECASE)

logger = logging.getLogger(__name__)


class Pan115Error(Exception):
    """115 直投失败。``kind`` 供调用方决定是否降级 / 熔断。"""

    def __init__(self, message: str, *, kind: str = "api") -> None:
        self.kind = kind
        super().__init__(message)


@dataclass(frozen=True)
class Pan115Link:
    """一条 115:// 秒传链接。"""

    name: str
    size: int
    sha1: str
    raw: str = ""


@dataclass(frozen=True)
class Pan115Entry:
    """115 目录里的一条（文件或子目录）。"""

    name: str
    is_dir: bool = False
    #: 文件的 fid 或目录的 cid
    id: str = ""
    size: int = 0
    sha1: str = ""


def _is_folder(entry: dict) -> bool:
    """115 网页文件列表里这一条是不是目录。

    目录条目带自己的 ``cid``，文件条目带 ``fid``（目录的 ``fid`` 是 0 或缺省）。
    两个字段都认，避免个别账号返回的字段不全时把目录当文件。
    """
    fid = str(entry.get("fid") or "0")
    if fid not in ("", "0"):
        return False
    return bool(str(entry.get("cid") or ""))


def file_basename(name: str) -> str:
    """只留文件名的最后一段。

    115 的 ``files[].file_name`` 在重复投递等场合会带上目录前缀
    （例如 ``Film/Film.mp4``），侧车命名时需要去掉目录部分。
    """
    text = unquote(str(name or "")).replace("\\", "/").strip()
    return posixpath.basename(text.rstrip("/")).strip()


def video_stem(name: str) -> str:
    """文件名去掉扩展名（NFO 要与视频同名，扩展名换成 .nfo）；带目录前缀的先剥掉。"""
    base = file_basename(name)
    index = base.rfind(".")
    return base[:index] if index > 0 else base


def normalize_endpoint(value: str, default: str = OSS_DEFAULT_ENDPOINT) -> str:
    """OSS 接入点统一成主机名。

    115 的 ``getuploadinfo.php`` 回的 ``endpoint`` 带协议头
    （``https://oss-cn-shenzhen.aliyuncs.com``），0.13.3 把它原样拼进
    ``https://{bucket}.{endpoint}/…``，主机名就成了 ``fhnfile.https``，上传直接
    ``[Errno -2] Name or service not known``。这里只留 netloc 里的主机名：去掉协议头、
    路径、尾斜杠、端口与空白，统一小写；空值退回默认接入点。
    """
    text = str(value or "").strip()
    if not text:
        return default
    if "//" not in text:
        # urlparse 没有协议头就认不出 netloc，补一个再解析（不改原值）
        text = f"https://{text}"
    try:
        host = urlparse(text).hostname or ""
    except ValueError:
        host = ""
    host = host.strip().strip("/").lower()
    return host or default


def ensure_http_url(value: str) -> str:
    """补全缺失的协议头（``gettokenurl`` 这类完整地址）；已有协议头的原样返回。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        return f"https:{text}"
    if "://" not in text:
        return f"https://{text}"
    return text


def oss_host(bucket: str, endpoint: str) -> str:
    """OSS 请求的主机名：``{bucket}.{endpoint}``，两边都先规整（协议头绝不能再进来）。"""
    host = normalize_endpoint(endpoint)
    name = str(bucket or "").strip().strip("/").lower()
    return f"{name}.{host}" if name else host


def _range_digest(sign_check: str, content: bytes) -> str:
    """按 115 要求的字节区间算 SHA1（``sign_check`` 形如 ``0-1048575``）。"""
    match = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*$", sign_check or "")
    if not match:
        return hashlib.sha1(content).hexdigest().upper()
    start, end = int(match.group(1)), int(match.group(2))
    chunk = content[start : end + 1] if end >= start else content[start:]
    return hashlib.sha1(chunk).hexdigest().upper()


def _clean_name(name: str) -> str:
    """文件名 / 目录名清洗：先剥目录前缀（见 ``file_basename``），再去控制字符、截断。"""
    name = posixpath.basename(str(name).replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ch >= " ").strip()
    return name[:NAME_MAX]


def _link_name(name: str) -> str:
    """``115://`` 链接里的名字：发帖人声明的文件名，不是路径。

    这里的 ``/`` / ``\\`` 在 115 的文件名里不合法，换成下划线（0.13.3 的既有行为）；
    它不参与 NFO 命名（那个用的是投递后列目录拿到的真文件名），所以不做 basename。
    真正带目录前缀的路径只出现在 115 接口返回的 ``file_name`` 里，那些一律走
    ``file_basename``。
    """
    name = unquote(name or "").replace("/", "_").replace("\\", "_")
    name = "".join(ch for ch in name if ch >= " ").strip()
    return name[:NAME_MAX]


def parse_115_links(text: str) -> list[Pan115Link]:
    """从任意文本里提取 115:// 链接（名称可含空格，按 ``|`` 分段）。

    格式：``115://名称|大小|SHA1|...``。名称允许空格与中文；后面的字段
    （有的链接带 MD5 / 标志位）忽略。大小必须是纯数字，SHA1 必须是 40 位十六进制，
    不满足就跳过，避免把帖子里的无关文字当真链接。
    """
    text = text or ""
    found: list[Pan115Link] = []
    seen: set[tuple[str, int]] = set()
    for match in _115_START.finditer(text):
        chunk = text[match.end() : match.end() + LINK_MAX]
        chunk = _LINK_STOP.split(chunk, 1)[0]
        parts = chunk.split("|")
        if len(parts) < 3:
            continue
        name = _link_name(parts[0])
        size_text = parts[1].strip()
        sha1 = parts[2].strip()
        if not name or not _DIGITS.match(size_text) or not _SHA1.match(sha1):
            continue
        try:
            size = int(size_text)
        except ValueError:
            continue
        if size <= 0:
            continue
        key = (sha1.upper(), size)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            Pan115Link(
                name=name,
                size=size,
                sha1=sha1.upper(),
                raw=f"115://{parts[0]}|{size_text}|{sha1}",
            )
        )
    return found


def pick_cookies(header: str) -> dict[str, str]:
    """从整段 Cookie 里挑出 115 登录态四项。"""
    found: dict[str, str] = {}
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name in COOKIE_KEYS and value:
            found[name] = value
    return found


def _errno_of(data: dict) -> int | None:
    for key in ("errno", "errNo", "errcode", "errCode", "code", "msg_code", "statuscode"):
        value = data.get(key)
        if value not in (None, "", 0, "0"):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def _int_field(data: dict, *keys: str) -> int | None:
    """原样读一个整数字段（0 也算读到了，``_errno_of`` 会把 0 当没有）。"""
    for key in keys:
        if key not in data:
            continue
        value = data.get(key)
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _first_str(data: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def magnet_info_hash(magnet: str) -> str:
    """磁力链接里的 btih（统一转成大写十六进制）；解析不出来返回空串。

    115 的 ``info_hash`` 是 SHA1 十六进制，磁力里两种写法都有：40 位十六进制，
    或 32 位 Base32（老式编码）。
    """
    match = _BTIH.search(magnet or "")
    if not match:
        return ""
    value = match.group(1)
    if len(value) == 40 and re.fullmatch(r"[0-9A-Fa-f]{40}", value):
        return value.upper()
    if len(value) == 32:
        try:
            return base64.b32decode(value.upper()).hex().upper()
        except (binascii.Error, ValueError):
            return ""
    return ""


def _offline_error_text(data: dict, default: str) -> str:
    """离线接口的失败原因：把 errno / errcode / errtype 原样带上，再附 115 的文案。"""
    raw = [
        f"{key}={data[key]}"
        for key in ("errno", "errcode", "errtype")
        if data.get(key) not in (None, "")
    ]
    message = _message_of(data)
    detail = f"（{'，'.join(raw)}）" if raw else ""
    return f"{default}{detail}" + (f"：{message}" if message else "")


def _offline_failure(data: dict, default: str) -> Pan115Error:
    """按 115 的约定把离线失败分成 登录失效 / 限流 / 其他，原文写进异常消息。"""
    text = _offline_error_text(data, default)
    errno = _int_field(data, "errno")
    errcode = _int_field(data, "errcode", "errCode")
    message = _message_of(data)
    if errno in AUTH_ERRNOS or errcode in AUTH_ERRNOS or "登录" in message or "失效" in message:
        return Pan115Error(f"115 登录已失效：{text}", kind="auth")
    if errno in RATE_ERRNOS or errcode in RATE_ERRNOS or "频繁" in message or "风控" in message:
        return Pan115Error(f"115 提示操作过于频繁：{text}", kind="rate")
    return Pan115Error(text, kind="api")


def _duplicate_of(data: dict) -> bool:
    """是不是「任务已存在」：以 errcode 10008 为准，中文文案只做兜底。"""
    if _int_field(data, "errcode", "errCode") == OFFLINE_EXISTS_ERRCODE:
        return True
    message = _message_of(data).lower()
    return any(word in message for word in ("已存在", "已经存在", "已添加", "重复", "exist"))


def _message_of(data: dict) -> str:
    for key in ("error", "msg", "error_msg", "message", "statusmsg"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _raise_for(data: dict, default: str) -> None:
    """按 115 的约定抛错：登录失效 / 限流 / 其他。"""
    errno = _errno_of(data)
    message = _message_of(data) or default
    if errno in AUTH_ERRNOS or "登录" in message or "失效" in message:
        raise Pan115Error(f"115 登录已失效：{message}", kind="auth")
    if errno in RATE_ERRNOS or "频繁" in message or "风控" in message:
        raise Pan115Error(f"115 提示操作过于频繁：{message}", kind="rate")
    raise Pan115Error(message or default, kind="api")


class Pan115Client:
    """用插件自己的 115 Cookie 直投（秒传 / 磁力离线）。"""

    def __init__(
        self,
        cookie: str,
        *,
        dir_id: str = "",
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.cookies = pick_cookies(cookie)
        missing = [key for key in COOKIE_KEYS if not self.cookies.get(key)]
        if missing:
            raise Pan115Error(
                f"115 Cookie 缺少 {', '.join(missing)}（需粘贴含 UID/CID/SEID/KID 的整段 Cookie）",
                kind="config",
            )
        self.user_id = self.cookies["UID"].split("_", 1)[0]
        if not _DIGITS.match(self.user_id):
            raise Pan115Error("115 Cookie 里的 UID 格式不对，无法取用户 ID", kind="config")
        self.dir_id = (dir_id or "").strip()
        if self.dir_id and not _DIGITS.match(self.dir_id):
            raise Pan115Error(
                "115 目标目录 ID 必须是纯数字（网盘地址栏 cid= 后面的数字）", kind="config"
            )
        self.timeout = timeout
        self._transport = transport
        self._userkey: str | None = None
        self._client: httpx.AsyncClient | None = None
        #: 登录失效后由调用方置 True，本轮不再尝试直投
        self.disabled = False

    @property
    def target(self) -> str:
        """秒传目标：U_1_<目录 id>，0 表示根目录。"""
        return f"U_1_{self.dir_id or '0'}"

    def _http(self) -> httpx.AsyncClient:
        # 115 的 Cookie 绑 IP 与 UA 的场景不多，但不要走宿主的下载代理；
        # trust_env=False 避免机器上的 HTTP_PROXY 把请求带去错误出口。
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                transport=self._transport,
                trust_env=False,
                follow_redirects=False,
                # 不要自动保存 115 的 Set-Cookie：登录态已显式放在请求头里，
                # 让客户端再存一份容易和头里的 Cookie 打架。
                cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _headers(self, *, ua: str = WEB_UA, referer: str = "") -> dict[str, str]:
        headers = {
            "user-agent": ua,
            "accept": "*/*",
            "cookie": "; ".join(f"{key}={self.cookies[key]}" for key in COOKIE_KEYS),
        }
        if referer:
            headers["referer"] = referer
        return headers

    async def _upload_key(self) -> str:
        if self._userkey:
            return self._userkey
        try:
            response = await self._http().get(
                "https://webapi.115.com/files/uploadinfo", headers=self._headers()
            )
        except httpx.TimeoutException as exc:
            raise Pan115Error("连接 115 超时（获取上传密钥）", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115：{exc}", kind="network") from exc
        if response.status_code in (401, 403):
            raise Pan115Error("115 拒绝访问（Cookie 可能已失效）", kind="auth")
        if response.status_code >= 500:
            raise Pan115Error(f"115 暂时不可用（HTTP {response.status_code}）", kind="network")
        try:
            data = response.json()
        except ValueError as exc:
            raise Pan115Error("115 返回了认不出的内容（获取上传密钥）", kind="api") from exc
        key = data.get("userkey") or (data.get("data") or {}).get("userkey")
        if not key:
            _raise_for(data, "115 没有给出上传密钥（Cookie 可能已失效）")
            raise Pan115Error("115 没有给出上传密钥", kind="api")
        self._userkey = str(key)
        return self._userkey

    async def _upload_init(
        self,
        *,
        name: str,
        sha1: str,
        size: int,
        dir_id: str,
        sign_key: str = "",
        sign_val: str = "",
    ) -> dict:
        """调用 115 上传初始化接口（秒传与真上传共用的第一步），返回解密后的响应。"""
        if self.disabled:
            raise Pan115Error("115 直投已停用", kind="auth")
        userkey = await self._upload_key()
        payload = {
            "appid": 0,
            "appversion": APP_VERSION,
            "topupload": "true",
            "target": f"U_1_{dir_id or '0'}",
            "sign_key": sign_key,
            "sign_val": sign_val,
            "fileid": sha1.upper(),
            "filename": name,
            "filesize": size,
            "path": "",
            "userid": self.user_id,
            "userkey": userkey,
        }
        params, body = make_upload_payload(payload)
        url = "https://uplb.115.com/4.0/initupload.php"
        headers = {
            **self._headers(ua=UPLOAD_UA),
            "content-type": "application/x-www-form-urlencoded",
        }
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await self._http().post(
                    url,
                    params={**params, "app_ver": APP_VERSION},
                    content=body,
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                last_error = Pan115Error("连接 115 秒传接口超时", kind="network")
                if attempt:
                    raise last_error from exc
                continue
            except httpx.TransportError as exc:
                last_error = Pan115Error(f"连不上 115：{exc}", kind="network")
                if attempt:
                    raise last_error from exc
                continue
            if response.status_code == 401 and not attempt:
                # 115 这个接口偶尔无故回 401，重试一次（p115client 的经验）。
                continue
            if response.status_code == 429:
                raise Pan115Error("115 限流（HTTP 429）", kind="rate")
            if response.status_code >= 500:
                raise Pan115Error(f"115 暂时不可用（HTTP {response.status_code}）", kind="network")
            if response.status_code >= 400:
                raise Pan115Error(f"115 秒传接口返回 HTTP {response.status_code}", kind="api")
            try:
                data = decrypt_response(response.content)
            except (ValueError, KeyError) as exc:
                raise Pan115Error("认不出 115 的秒传响应，接口可能已改版", kind="api") from exc
            # 有的返回把结果放在 data 里，合并成一层方便取字段
            inner = data.get("data")
            if isinstance(inner, dict):
                data = {**data, **inner}
            return data
        raise last_error or Pan115Error("115 秒传请求失败", kind="network")

    async def rapid_upload(self, link: Pan115Link, *, dir_id: str | None = None) -> dict:
        """按 SHA1 + 大小秒传，返回 ``{pickcode, ...}``；未命中抛 ``kind=notfound``。

        ``dir_id`` 给了就投这个目录（媒体库中作品各用一个子目录），默认用客户端设置。
        """
        target_cid = str(dir_id if dir_id is not None else self.dir_id) or "0"
        data = await self._upload_init(
            name=link.name, sha1=link.sha1, size=link.size, dir_id=target_cid
        )
        status = int(data.get("status") or 0)
        if status == 2:
            pickcode = str(data.get("pickcode") or data.get("pick_code") or "")
            return {
                "mode": "rapid",
                "pickcode": pickcode,
                "sha1": link.sha1,
                "size": link.size,
                "name": link.name,
                "cid": target_cid,
            }
        if status == 1:
            raise Pan115Error("115 上没有这个文件，秒传未命中", kind="notfound")
        if status in (6, 7, 8):
            raise Pan115Error(
                "115 要求二次校验（服务器可能没有该文件，插件没有本地文件可校验）",
                kind="notfound",
            )
        message = _message_of(data) or (
            data.get("msg") if isinstance(data.get("msg"), str) else ""
        )
        if data.get("state") is False or _errno_of(data):
            _raise_for(data, f"115 秒传失败（状态 {status}）")
        raise Pan115Error(message or f"115 秒传失败（状态 {status}）", kind="api")

    async def offline_add(self, magnet: str, *, dir_id: str | None = None) -> dict:
        """把磁力或 ED2K 链接提交为 115 云下载任务，返回 ``{task_id, file_id, pick_code, …}``。

        115 这个接口提交成功只回 ``{"state":true,"errno":0}``（没有 task_id），重复提交
        回 ``errcode=10008``（「任务已存在」，语义是成功）。所以：

        - 判重以 ``errcode == 10008`` 为准，中文「已存在」只做兜底；
        - 提交后按 info_hash 查一次 ``ac=task_lists``，把真实的 task_id / file_id /
          pick_code / status 回填；查不到不影响这次投递（115 建任务有延迟）；
        - ``state=false`` 且不是 10008 时，把 errno / errcode / error_msg 原样写进异常。
        """
        if self.disabled:
            raise Pan115Error("115 直投已停用", kind="auth")
        info_hash = magnet_info_hash(magnet)
        target_cid = str(dir_id if dir_id is not None else self.dir_id) or "0"
        params = {"ct": "lixian", "ac": "add_task_url", "url": magnet}
        # wp_path_id = 保存到哪个目录（115 网盘地址栏 cid=）；0 是根目录
        params["wp_path_id"] = target_cid
        try:
            response = await self._http().get(
                "https://115.com/web/lixian/",
                params=params,
                headers=self._headers(referer="https://115.com/web/lixian/"),
            )
        except httpx.TimeoutException as exc:
            raise Pan115Error("连接 115 离线接口超时", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115：{exc}", kind="network") from exc
        if response.status_code in (401, 403):
            raise Pan115Error("115 拒绝访问（Cookie 可能已失效）", kind="auth")
        if response.status_code >= 500:
            raise Pan115Error(f"115 暂时不可用（HTTP {response.status_code}）", kind="network")
        try:
            data = response.json()
        except ValueError as exc:
            raise Pan115Error(
                "115 离线接口返回了网页（Cookie 可能已失效，或接口已改版）", kind="api"
            ) from exc
        if not isinstance(data, dict):
            raise Pan115Error("115 离线接口返回了认不出的内容", kind="api")

        state = data.get("state")
        duplicate = _duplicate_of(data)
        if state is not True and not duplicate:
            raise _offline_failure(data, "115 离线任务提交失败")

        result: dict = {"mode": "offline", "magnet": magnet, "cid": target_cid}
        if duplicate:
            result["duplicate"] = True
        info_hash = str(data.get("info_hash") or "").upper() or info_hash
        if info_hash:
            result["info_hash"] = info_hash
        # 提交响应 / 重复响应里的 files[] 已经带了 file_id、pick_code，先用上
        source = {**(data.get("data") if isinstance(data.get("data"), dict) else {}), **data}
        for key in ("task_id", "taskid", "file_id", "pick_code", "status"):
            value = source.get(key)
            if value not in (None, ""):
                result[self._result_key(key)] = value
        result.update(self._file_fields(data))

        # 接口不回 task_id：按 info_hash 去任务列表里找真实的那一条
        task = await self.find_task(info_hash) if info_hash else None
        if task:
            for key in ("task_id", "file_id", "pick_code", "status"):
                if task.get(key) not in (None, "") and not result.get(key):
                    result[key] = task[key]
            logger.info(
                "115 离线任务已回填：info_hash %s，task_id %s，status %s",
                info_hash or "（无）", result.get("task_id") or "（未返回）",
                result.get("status", "（未返回）"),
            )
        else:
            logger.info(
                "115 离线任务已提交（info_hash %s），任务列表里暂未找到对应条目",
                info_hash or "（无）",
            )
        return result

    @staticmethod
    def _result_key(key: str) -> str:
        return {"taskid": "task_id"}.get(key, key)

    @staticmethod
    def _file_fields(data: dict) -> dict:
        """重复响应的 ``files[]`` 里常带 file_id / pick_code / 文件名，能填就填。"""
        files = data.get("files")
        if not isinstance(files, list) or not files or not isinstance(files[0], dict):
            return {}
        first = files[0]
        found = {
            "file_id": _first_str(first, ("file_id", "fileid", "fid")),
            "pick_code": _first_str(first, ("pick_code", "pickcode")),
            "name": _first_str(first, ("file_name", "name")),
        }
        return {key: value for key, value in found.items() if value}

    async def _task_lists_page(self, page: int) -> dict | None:
        """取一页离线任务列表；失败返回 None（查不到不影响已经提交成功的任务）。"""
        params = {"ct": "lixian", "ac": "task_lists", "page": page}
        try:
            response = await self._http().get(
                "https://115.com/web/lixian/",
                params=params,
                headers=self._headers(referer="https://115.com/web/lixian/"),
            )
        except httpx.TimeoutException:
            logger.warning("查 115 离线任务列表超时（第 %d 页）", page)
            return None
        except httpx.TransportError as exc:
            logger.warning("查 115 离线任务列表失败（第 %d 页）：%s", page, exc)
            return None
        if response.status_code != 200:
            logger.warning("查 115 离线任务列表返回 HTTP %d（第 %d 页）", response.status_code, page)
            return None
        try:
            data = response.json()
        except ValueError:
            logger.warning("查 115 离线任务列表返回了网页（第 %d 页）", page)
            return None
        if not isinstance(data, dict) or data.get("state") is False:
            reason = _offline_error_text(data, "查 115 离线任务列表失败") if isinstance(data, dict) else ""
            logger.warning("查 115 离线任务列表失败（第 %d 页）：%s", page, reason)
            return None
        return data

    async def find_task(
        self, info_hash: str, *, name: str = "", size: int | None = None
    ) -> dict | None:
        """在离线任务列表里按 info_hash 找刚提交的任务；找不到返回 None。

        任务列表分页（每页 30 条），第一页不一定有：逐页翻，翻到 ``pagecount`` 或空页为止，
        最多 ``TASK_PAGES_MAX`` 页。ED2K 可用文件名和字节数回查，且仅在分页扫描完毕后接受唯一匹配。
        """
        target = (info_hash or "").upper()
        wanted_name = _clean_name(name) if name else ""
        if not target and not (wanted_name and size):
            return None
        fallback = []
        for page in range(1, TASK_PAGES_MAX + 1):
            data = await self._task_lists_page(page)
            if data is None:
                return None
            # 115 的离线任务列表有两代响应：老包装在 data，现网（web/lixian，
            # ct=lixian&ac=task_lists）把这一页平铺在 tasks。两种都认，认不出才算查不到。
            entries = data.get("tasks")
            if not isinstance(entries, list):
                entries = data.get("data")
                if isinstance(entries, dict):
                    entries = entries.get("list") or entries.get("data") or []
            if not isinstance(entries, list):
                return None
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                hashes = {
                    str(entry.get(key) or "").upper() for key in ("info_hash", "sha1")
                } - {""}
                matched = bool(target) and target in hashes
                if matched:
                    return self._task_summary(entry)
                if (
                    wanted_name and size is not None
                    and _clean_name(str(entry.get("name") or "")) == wanted_name
                    and _int_field(entry, "size", "file_size") == size
                ):
                    fallback.append(self._task_summary(entry))
            pagecount = _int_field(data, "pagecount", "page_count")
            if not entries or (pagecount and page >= pagecount):
                return fallback[0] if len(fallback) == 1 else None
        return None

    @staticmethod
    def _task_summary(entry: dict) -> dict:
        """任务列表条目 → 处理记录要的那几个字段。"""
        summary = {
            "task_id": _first_str(entry, ("task_id", "taskid", "info_hash")),
            "file_id": _first_str(entry, ("file_id", "fileid", "fid")),
            "pick_code": _first_str(entry, ("pick_code", "pickcode")),
            "info_hash": str(entry.get("info_hash") or "").upper(),
            "name": _first_str(entry, ("name", "file_name")),
        }
        if entry.get("status") not in (None, ""):
            summary["status"] = entry["status"]
        return {key: value for key, value in summary.items() if value not in (None, "")}

    # ---- 媒体库目录：建子目录、列目录、写同名 NFO / 封面 ---------------------

    async def _web_request(
        self, method: str, path: str, *, params: dict | None = None, data: dict | None = None
    ) -> dict:
        """打一次 115 网页接口（webapi.115.com），返回 JSON；各类失败统一翻译成 Pan115Error。"""
        url = f"{WEBAPI}{path}"
        headers = self._headers(referer="https://115.com/")
        try:
            response = await self._http().request(
                method, url, params=params, data=data, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise Pan115Error("连接 115 超时", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115：{exc}", kind="network") from exc
        if response.status_code in (401, 403):
            raise Pan115Error("115 拒绝访问（Cookie 可能已失效）", kind="auth")
        if response.status_code == 429:
            raise Pan115Error("115 限流（HTTP 429）", kind="rate")
        if response.status_code >= 500:
            raise Pan115Error(f"115 暂时不可用（HTTP {response.status_code}）", kind="network")
        try:
            payload = response.json()
        except ValueError as exc:
            raise Pan115Error("115 返回了网页（Cookie 可能已失效）", kind="api") from exc
        if not isinstance(payload, dict):
            raise Pan115Error("115 返回了认不出的内容", kind="api")
        return payload

    async def _directory_page(self, cid: str, *, limit: int, offset: int = 0) -> dict:
        payload = await self._web_request(
            "GET",
            "/files",
            params={
                "aid": 1,
                "cid": str(cid or "0"),
                "o": "user_ptime",
                "asc": 0,
                "offset": offset,
                "show_dir": 1,
                "limit": limit,
                "natsort": 1,
                "format": "json",
            },
        )
        if payload.get("state") is False:
            raise _offline_failure(payload, "列 115 目录失败")
        return payload

    async def directory_ancestors(self, cid: str) -> tuple[str, ...]:
        """按根到目标顺序读取 115 的目录路径，确认响应确实指向目标 CID。"""
        parts = await self.directory_path_parts(cid)
        return tuple(part_id for part_id, _ in parts)

    async def directory_path_parts(self, cid: str) -> tuple[tuple[str, str], ...]:
        """按根到目标顺序读取 115 目录的 ``(cid, name)`` 链路。"""
        if cid == "0":
            return (("0", ""),)
        path = (await self._directory_page(cid, limit=1)).get("path")
        if not isinstance(path, list):
            return ()
        parts: list[tuple[str, str]] = []
        for part in path:
            if not isinstance(part, dict):
                return ()
            part_id = str(part.get("cid", ""))
            if not part_id.isdecimal():
                return ()
            part_name = str(part.get("name") or "").strip()
            parts.append((part_id, part_name))
        if not parts or parts[-1][0] != cid:
            return ()
        return tuple(parts)

    async def list_dir(
        self, cid: str, *, limit: int = LIST_LIMIT, offset: int = 0, require_complete: bool = False
    ) -> list[Pan115Entry]:
        """列一页目录。require_complete 用于收尾操作，无法确认列表完整时抛错。"""
        payload = await self._directory_page(cid, limit=limit, offset=offset)
        entries = payload.get("data")
        if isinstance(entries, dict):
            entries = entries.get("list", entries.get("data")) if require_complete else (
                entries.get("list") or entries.get("data") or []
            )
        if require_complete:
            count = str(payload.get("count", ""))
            if (
                not isinstance(entries, list) or len(entries) >= limit
                or (count and (not count.isdecimal() or int(count) != len(entries)))
            ):
                raise Pan115Error("无法确认 115 目录列表完整", kind="api")
        if not isinstance(entries, list):
            return []
        result: list[Pan115Entry] = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            name = str(item.get("n") or item.get("name") or "").strip()
            if not name:
                continue
            folder = _is_folder(item)
            # 目录用**自己的** cid；文件用 fid。文件条目上的 cid 是父目录 id，
            # 绝不能拿它当文件 id——否则移动 / 删除作用到整个父目录上。
            entry_id = (
                str(item.get("cid") or "") if folder else str(item.get("fid") or "")
            )
            result.append(
                Pan115Entry(
                    name=name,
                    is_dir=folder,
                    id=entry_id,
                    size=int(item.get("s") or item.get("size") or 0),
                    sha1=str(item.get("sha") or "").upper(),
                )
            )
        if require_complete and (
            len(result) != len(entries) or any(entry.id in ("", "0") for entry in result)
        ):
            raise Pan115Error("115 目录列表含无法识别的条目", kind="api")
        return result

    async def find_entry(self, parent: str, name: str, *, entry_id: str = "") -> Pan115Entry | None:
        """在父目录中按名称或 ID 查找，支持超过一页的媒体库根目录。"""
        offset = 0
        previous = None
        while True:
            entries = await self.list_dir(parent, offset=offset)
            match = next(
                (entry for entry in entries if entry.name.casefold() == name.casefold() or (entry_id and entry.id == entry_id)),
                None,
            )
            if match is not None:
                return match
            if len(entries) < LIST_LIMIT:
                return None
            if entries == previous:
                raise Pan115Error("115 目录分页重复")
            previous = entries
            offset += LIST_LIMIT

    async def mkdir(self, parent_id: str, name: str, *, exclusive: bool = False) -> str:
        """在 parent_id 下新建目录，返回新目录 cid（名字已存在时返回已有目录的 cid）。"""
        clean = _clean_name(name)
        if not clean:
            raise Pan115Error("目录名不能为空", kind="config")
        payload = await self._web_request(
            "POST", "/files/add", data={"pid": str(parent_id or "0"), "cname": clean}
        )
        cid = str(payload.get("cid") or payload.get("file_id") or "")
        if payload.get("state") is not False and cid:
            return cid
        # 已存在同名目录 / 返回不带 cid：回查父目录拿 cid
        message = _message_of(payload)
        if not exclusive and (payload.get("state") is not False or "已存在" in message):
            for entry in await self.list_dir(parent_id):
                if entry.is_dir and entry.name == clean:
                    return entry.id
        raise Pan115Error(
            f"新建 115 目录 {clean} 失败" + (f"：{message}" if message else ""), kind="api"
        )

    async def ensure_dir(self, parent_id: str, name: str) -> str:
        """确保 parent_id 下有一个 name 子目录，返回它的 cid（有就复用，没就新建）。"""
        clean = _clean_name(name)
        existing = await self.find_entry(parent_id, clean)
        if existing is not None:
            if not existing.is_dir:
                raise Pan115Error(f"115 路径 {clean} 已被同名文件占用", kind="api")
            return existing.id
        return await self.mkdir(parent_id, clean)

    async def put_file(self, name: str, content: bytes, *, dir_id: str) -> dict:
        """把一小段字节上传进 115 目录（写 NFO / poster.jpg 用）。

        115 没有直接写文本文件的接口，跟普通上传一样走「初始化 → 传 OSS → 115 回调登记」：
        - 初始化：服务器上已有同 SHA1 的文件时直接秒传（status=2）；
        - 否则拿到 bucket/object/callback，向 OSS 单次 PUT 上传，回调后 115 登记文件。
        失败抛 Pan115Error，由调用方降级（元数据写不上不影响已经投出去的视频）。
        """
        if self.disabled:
            raise Pan115Error("115 直投已停用", kind="auth")
        clean = _clean_name(name)
        if not clean:
            raise Pan115Error("文件名不能为空", kind="config")
        if len(content) > PUT_FILE_MAX:
            raise Pan115Error(
                f"文件 {clean} 有 {len(content)} 字节，超过小文件上传上限 {PUT_FILE_MAX}",
                kind="config",
            )
        target_cid = str(dir_id or self.dir_id) or "0"
        sha1 = hashlib.sha1(content).hexdigest().upper()
        data = await self._upload_init(
            name=clean, sha1=sha1, size=len(content), dir_id=target_cid
        )
        status = int(data.get("status") or 0)
        if status == 7:
            sign_key = str(data.get("sign_key") or "")
            sign_check = str(data.get("sign_check") or "")
            if not sign_key or not sign_check:
                raise Pan115Error("115 要求二次校验但没给校验串", kind="api")
            data = await self._upload_init(
                name=clean,
                sha1=sha1,
                size=len(content),
                dir_id=target_cid,
                sign_key=sign_key,
                sign_val=_range_digest(sign_check, content),
            )
            status = int(data.get("status") or 0)
        if status == 2:
            return {"name": clean, "cid": target_cid, "sha1": sha1, "reuse": True}
        if status != 1:
            message = _message_of(data)
            raise Pan115Error(
                f"115 不接受上传 {clean}（状态 {status}）" + (f"：{message}" if message else ""),
                kind="api",
            )
        bucket = str(data.get("bucket") or "")
        object_key = str(data.get("object") or "")
        callback = data.get("callback") if isinstance(data.get("callback"), dict) else {}
        if not bucket or not object_key:
            raise Pan115Error("115 没有返回上传地址", kind="api")
        token = await self._oss_token()
        await self._oss_put(bucket, object_key, content, token, callback)
        return {"name": clean, "cid": target_cid, "sha1": sha1, "reuse": False}

    # ---- 网盘管理：移动文件、删进回收站（清理广告用） ---------------------

    async def move_files(self, fids, to_cid: str) -> int:
        """把文件或目录移到 ``to_cid``，返回受理的条数。

        115 没有单独的「移动」概念，换父目录就是移动：``POST webapi.115.com/files/move``，
        ``pid`` 是目标目录 cid，``fid[0]`` / ``fid[1]`` … 是要移的文件 id（与 115 网页版
        自己的请求一致）。目标目录里已有同名文件时由 115 自行改名，不覆盖。
        失败抛 ``Pan115Error``，由调用方决定退到回收站还是放弃。
        """
        ids = [str(fid) for fid in fids or [] if str(fid or "").strip()]
        if not ids:
            return 0
        data: dict[str, str] = {"pid": str(to_cid or "0")}
        for index, fid in enumerate(ids):
            data[f"fid[{index}]"] = fid
        payload = await self._web_request("POST", "/files/move", params={"aid": 1}, data=data)
        if payload.get("state") is not True:
            raise _offline_failure(payload, "移动 115 条目失败")
        return len(ids)

    async def rename_files(self, mapping: dict[str, str]) -> dict[str, str]:
        """批量重命名 115 文件或目录（``POST /files/batch_rename``）。"""
        cleaned: dict[str, str] = {}
        data: dict[str, str] = {}
        for fid, new_name in (mapping or {}).items():
            fid_str = str(fid or "").strip()
            clean = _clean_name(new_name)
            if not fid_str or not clean:
                continue
            cleaned[fid_str] = clean
            data[f"files_new_name[{fid_str}]"] = clean
        if not data:
            return {}
        payload = await self._web_request("POST", "/files/batch_rename", data=data)
        if payload.get("state") is not True:
            raise _offline_failure(payload, "重命名 115 条目失败")
        return cleaned

    async def recycle_files(self, fids) -> int:
        """逐个请求回收文件或空目录，返回成功条数，失败抛 Pan115Error。"""
        ids = [str(fid) for fid in fids or [] if str(fid or "").strip()]
        for fid in ids:
            payload = await self._web_request(
                "POST", "/rb/delete", params={"aid": 1}, data={"fid[0]": fid},
            )
            if payload.get("state") is not True:
                raise _offline_failure(payload, "115 回收失败（/rb/delete）")
        return len(ids)

    async def _oss_token(self) -> dict:
        """取 115 上传用的 OSS 接入点与临时密钥（getuploadinfo → gettoken）。"""
        try:
            response = await self._http().get(UPLOAD_INFO_URL, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise Pan115Error("连接 115 超时（获取上传接入点）", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115：{exc}", kind="network") from exc
        if response.status_code >= 400:
            raise Pan115Error(f"获取 115 上传接入点失败（HTTP {response.status_code}）", kind="api")
        try:
            payload = response.json()
        except ValueError as exc:
            raise Pan115Error("115 上传接入点返回了网页", kind="api") from exc
        endpoint = normalize_endpoint(payload.get("endpoint"))
        token_url = ensure_http_url(payload.get("gettokenurl"))
        if not token_url:
            raise Pan115Error("115 没有给出上传密钥地址", kind="api")
        try:
            response = await self._http().get(token_url, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise Pan115Error("连接 115 超时（获取上传密钥）", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115：{exc}", kind="network") from exc
        try:
            token = response.json()
        except ValueError as exc:
            raise Pan115Error("115 上传密钥返回了网页", kind="api") from exc
        data = token.get("data") if isinstance(token.get("data"), dict) else token
        result = {
            "endpoint": endpoint,
            "access_key_id": str(data.get("AccessKeyId") or data.get("access_key_id") or ""),
            "access_key_secret": str(
                data.get("AccessKeySecret") or data.get("access_key_secret") or ""
            ),
            "security_token": str(data.get("SecurityToken") or data.get("security_token") or ""),
        }
        # 密钥里偶尔也会回一个带协议头的接入点：一律只留主机名
        if data.get("endpoint"):
            result["endpoint"] = normalize_endpoint(data.get("endpoint"), endpoint)
        if not (result["access_key_id"] and result["access_key_secret"]):
            raise Pan115Error("115 上传密钥不完整", kind="api")
        return result

    async def _oss_put(
        self, bucket: str, object_key: str, content: bytes, token: dict, callback: dict
    ) -> None:
        """向 115 的 OSS 桶单次 PUT 一个文件；OSS 会按 callback 回调 115 登记文件。"""
        date = formatdate(usegmt=True)
        content_type = "application/octet-stream"
        # bucket / object 都先规整：任何一边带尾斜杠或前缀斜杠都会拼出坏 URL
        bucket = str(bucket or "").strip().strip("/")
        object_key = str(object_key or "").strip().lstrip("/")
        headers = {
            "date": date,
            "content-type": content_type,
            "x-oss-security-token": token["security_token"],
        }
        raw_callback = str(callback.get("callback") or "")
        if raw_callback:
            headers["x-oss-callback"] = _base64_text(raw_callback)
        raw_var = str(callback.get("callback_var") or "")
        if raw_var:
            headers["x-oss-callback-var"] = _base64_text(raw_var)
        canonical = "".join(
            f"{key}:{headers[key]}\n" for key in sorted(headers) if key.startswith("x-oss-")
        )
        string_to_sign = (
            f"PUT\n\n{content_type}\n{date}\n{canonical}/{bucket}/{object_key}"
        )
        signature = base64.b64encode(
            hmac.new(
                token["access_key_secret"].encode(), string_to_sign.encode(), hashlib.sha1
            ).digest()
        ).decode()
        headers["authorization"] = f"OSS {token['access_key_id']}:{signature}"
        # 协议头统一在这里补：endpoint 只当主机名用（见 normalize_endpoint）
        url = f"https://{oss_host(bucket, token['endpoint'])}/{quote(object_key)}"
        try:
            response = await self._http().put(url, content=content, headers=headers)
        except httpx.TimeoutException as exc:
            raise Pan115Error("上传 115 文件超时", kind="network") from exc
        except httpx.TransportError as exc:
            raise Pan115Error(f"连不上 115 存储：{exc}", kind="network") from exc
        if response.status_code == 203:
            # OSS 的回调偶尔回 203，内容里带错误码；按成功率口径当失败处理
            raise Pan115Error("115 存储回调未确认", kind="api")
        if response.status_code >= 400:
            raise Pan115Error(
                f"上传 115 文件失败（HTTP {response.status_code}）", kind="api"
            )


def _base64_text(value: str) -> str:
    """callback 字段本身可能已经是 base64，是就不再编一次（编两次 OSS 会拒）。"""
    try:
        decoded = base64.b64decode(value, validate=True)
        if decoded[:1] in (b"{", b"["):
            return value
    except (binascii.Error, ValueError):
        pass
    return base64.b64encode(value.encode()).decode()



def describe_link(link: Pan115Link | None) -> str:
    """链接的可读摘要（写日志用，不泄露完整链接）。"""
    if link is None:
        return ""
    return f"{link.name}（{link.size} 字节，SHA1 {link.sha1[:8]}…）"


def magnet_name(magnet: str) -> str:
    """从磁力链接的 ``dn`` 参数取显示名；取不到返回空串。"""
    match = re.search(r"[?&]dn=([^&]+)", magnet or "")
    return unquote(match.group(1)) if match else ""


def short_magnet(magnet: str) -> str:
    """磁力链接截断显示（日志 / 记录里不存整串）。"""
    return (magnet or "")[:60] + ("…" if len(magnet or "") > 60 else "")


__all__ = [
    "DirectChoice",
    "Pan115Client",
    "Pan115Entry",
    "Pan115Error",
    "Pan115Link",
    "choose_direct",
    "classify_file_list",
    "describe_link",
    "ensure_http_url",
    "file_basename",
    "magnet_info_hash",
    "magnet_name",
    "normalize_endpoint",
    "oss_host",
    "parse_115_links",
    "pick_cookies",
    "short_magnet",
    "video_stem",
]
