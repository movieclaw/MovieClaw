"""115 秒传所需的报文构造：AES-128-CBC、CRC32、LZ4 解压。

115 的上传初始化接口（``uplb.115.com/4.0/initupload.php``）要求把表单参数用
固定 Key/IV 的 AES-128-CBC 加密（115 自己叫 ECDH），响应也是同一套加密（外层
再套一段 LZ4 分块压缩）。协议来自公开实现（p115cipher），这里用标准库自己实现，
不引入 p115cipher / pycryptodome / cryptography 依赖：

- AES-128-CBC：本文件里的小型 AES 实现，只处理 16 字节块，够加密几百字节的
  上传参数；
- ``k_ec``：把时间戳和固定公钥拼成 token，CRC32 校验；
- ``make_upload_payload``：按 115 的规则算 ``sig`` / ``token`` 并加密；
- ``decrypt_response``：先当明文 JSON，失败再 AES 解密，还不成再 LZ4 解压。

所有常量与算法口径来自 p115cipher 0.0.6（GPL-3.0）的公开协议说明，本文件是
独立的 BSD/MIT 项目内的重新实现，不复制其代码。
"""

from __future__ import annotations

import json
from base64 import b64encode
from binascii import b2a_hex, crc32
from hashlib import md5, sha1
from time import time
from urllib.parse import urlencode

#: 上传 token 的 CRC 盐
CRC_SALT = b"^j>WD3Kr?J2gLFjD4W2y@"
#: 上传 token 的 MD5 盐
MD5_SALT = b"Qclm8MGWUv59TnrR0XPg"
#: 上传 token 里带的固定公钥
AES_PUBKEY = bytes.fromhex(
    "1d030e80a178dceececda377de128d8ed9ddcf55ae61ed46ea121a1cfc81"
)
#: 上传报文 AES-128 Key / IV（固定值）
AES_KEY = bytes.fromhex("fb1a19d652f5aaf7bc651d0f69bf422f")
AES_IV = bytes.fromhex("69bf422f49960550a0ad44ec3446cb4c")


# ---------------------------------------------------------------------------
# AES-128（只做单块加解密，CBC 在下面拼）
# ---------------------------------------------------------------------------


def _xtime(value: int) -> int:
    value <<= 1
    if value & 0x100:
        value ^= 0x11B
    return value & 0xFF


def _gmul(a: int, b: int) -> int:
    """GF(2^8) 乘法（AES 多项式 0x11B）。"""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = _xtime(a)
        b >>= 1
    return result


def _build_sbox() -> tuple[bytes, bytes]:
    """生成 AES S 盒与逆 S 盒（GF 求逆 + 仿射变换）。"""
    inverse = [0] * 256
    for value in range(1, 256):
        for other in range(1, 256):
            if _gmul(value, other) == 1:
                inverse[value] = other
                break

    def rotl(value: int, shift: int) -> int:
        return ((value << shift) | (value >> (8 - shift))) & 0xFF

    sbox = bytearray(256)
    for value in range(256):
        inv = inverse[value]
        sbox[value] = inv ^ rotl(inv, 1) ^ rotl(inv, 2) ^ rotl(inv, 3) ^ rotl(inv, 4) ^ 0x63
    inv_sbox = bytearray(256)
    for index, value in enumerate(sbox):
        inv_sbox[value] = index
    return bytes(sbox), bytes(inv_sbox)


_SBOX, _INV_SBOX = _build_sbox()
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _expand_key(key: bytes) -> list[bytes]:
    if len(key) != 16:
        raise ValueError("AES-128 需要 16 字节密钥")
    words = [list(key[index : index + 4]) for index in range(0, 16, 4)]
    for index in range(4, 44):
        temp = list(words[index - 1])
        if index % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[byte] for byte in temp]
            temp[0] ^= _RCON[index // 4 - 1]
        words.append([words[index - 4][pos] ^ temp[pos] for pos in range(4)])
    return [
        bytes(byte for word in words[index * 4 : index * 4 + 4] for byte in word)
        for index in range(11)
    ]


def _add_round_key(state: list[int], round_key: bytes) -> None:
    for index in range(16):
        state[index] ^= round_key[index]


def _sub_bytes(state: list[int], box: bytes) -> None:
    for index in range(16):
        state[index] = box[state[index]]


def _shift_rows(state: list[int]) -> None:
    # 状态按列优先平铺：index = 4 * 列 + 行；行 r 左移 r 位
    for row in range(1, 4):
        column = [state[4 * col + row] for col in range(4)]
        column = column[row:] + column[:row]
        for col in range(4):
            state[4 * col + row] = column[col]


def _inv_shift_rows(state: list[int]) -> None:
    for row in range(1, 4):
        column = [state[4 * col + row] for col in range(4)]
        column = column[-row:] + column[:-row]
        for col in range(4):
            state[4 * col + row] = column[col]


def _mix_columns(state: list[int]) -> None:
    for col in range(4):
        base = 4 * col
        a0, a1, a2, a3 = state[base : base + 4]
        state[base] = _xtime(a0) ^ (_xtime(a1) ^ a1) ^ a2 ^ a3
        state[base + 1] = a0 ^ _xtime(a1) ^ (_xtime(a2) ^ a2) ^ a3
        state[base + 2] = a0 ^ a1 ^ _xtime(a2) ^ (_xtime(a3) ^ a3)
        state[base + 3] = (_xtime(a0) ^ a0) ^ a1 ^ a2 ^ _xtime(a3)


def _inv_mix_columns(state: list[int]) -> None:
    for col in range(4):
        base = 4 * col
        a0, a1, a2, a3 = state[base : base + 4]
        state[base] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
        state[base + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
        state[base + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
        state[base + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)


def _encrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    state = list(block)
    _add_round_key(state, round_keys[0])
    for round_index in range(1, 10):
        _sub_bytes(state, _SBOX)
        _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, round_keys[round_index])
    _sub_bytes(state, _SBOX)
    _shift_rows(state)
    _add_round_key(state, round_keys[10])
    return bytes(state)


def _decrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    state = list(block)
    _add_round_key(state, round_keys[10])
    for round_index in range(9, 0, -1):
        _inv_shift_rows(state)
        _sub_bytes(state, _INV_SBOX)
        _add_round_key(state, round_keys[round_index])
        _inv_mix_columns(state)
    _inv_shift_rows(state)
    _sub_bytes(state, _INV_SBOX)
    _add_round_key(state, round_keys[0])
    return bytes(state)


def _pad(data: bytes) -> bytes:
    size = 16 - len(data) % 16
    return data + bytes([size]) * size


def _unpad(data: bytes) -> bytes:
    if not data:
        return data
    size = data[-1]
    if 0 < size <= 16 and data[-size:] == bytes([size]) * size:
        return data[:-size]
    return data


def aes_cbc_encrypt(data: bytes, key: bytes = AES_KEY, iv: bytes = AES_IV) -> bytes:
    """AES-128-CBC 加密（PKCS#7 填充）。"""
    round_keys = _expand_key(key)
    output = bytearray()
    previous = iv
    padded = _pad(data)
    for offset in range(0, len(padded), 16):
        block = bytes(
            a ^ b for a, b in zip(padded[offset : offset + 16], previous, strict=True)
        )
        previous = _encrypt_block(block, round_keys)
        output += previous
    return bytes(output)


def aes_cbc_decrypt(data: bytes, key: bytes = AES_KEY, iv: bytes = AES_IV) -> bytes:
    """AES-128-CBC 解密（宽松去 PKCS#7 填充）。"""
    round_keys = _expand_key(key)
    output = bytearray()
    previous = iv
    for offset in range(0, len(data) - len(data) % 16, 16):
        block = data[offset : offset + 16]
        plain = _decrypt_block(block, round_keys)
        output += bytes(a ^ b for a, b in zip(plain, previous, strict=True))
        previous = block
    return _unpad(bytes(output))


# ---------------------------------------------------------------------------
# 115 的上传 token / 报文
# ---------------------------------------------------------------------------


def _le32(value: int) -> bytes:
    return int(value).to_bytes(4, "little")


def k_ec(timestamp: int) -> bytes:
    """生成上传请求的 ``k_ec`` 参数（时间戳 + 固定公钥 + CRC32，Base64）。"""
    token = bytearray()
    token += AES_PUBKEY[:15]
    token += b"\x00s\x00\x00\x00"
    token += _le32(timestamp)
    token += AES_PUBKEY[15:]
    token += b"\x00\x01\x00\x00\x00"
    token += _le32(crc32(CRC_SALT + bytes(token)) & 0xFFFFFFFF)
    return b64encode(bytes(token))


def make_upload_payload(payload: dict, *, now: int | None = None) -> tuple[dict, bytes]:
    """按 115 的规则补 ``t`` / ``sig`` / ``token``，返回 (查询参数, 加密后的请求体)。"""
    data = {key: value for key, value in payload.items()}
    timestamp = data["t"] = int(time() if now is None else now)

    sig = sha1(str(data["userkey"]).encode("ascii"))
    sig.update(
        b2a_hex(
            sha1(
                f"{data['userid']}{data['fileid']}{data['target']}0".encode("ascii")
            ).digest()
        )
    )
    sig.update(b"000000")
    data["sig"] = sig.hexdigest().upper()

    token = md5(MD5_SALT)
    token.update(
        f"{data['fileid']}{data['filesize']}{data['sign_key']}{data['sign_val']}"
        f"{data['userid']}{timestamp}".encode("ascii")
    )
    token.update(b2a_hex(md5(f"{int(data['userid'])}".encode("ascii")).digest()))
    token.update(str(data["appversion"]).encode("ascii"))
    data["token"] = token.hexdigest()

    body = urlencode(sorted((key, str(value)) for key, value in data.items() if value))
    return {"k_ec": k_ec(timestamp).decode("ascii")}, aes_cbc_encrypt(body.encode("latin-1"))


# ---------------------------------------------------------------------------
# 响应解密（115 返回 AES 密文，里面通常是 LZ4 压缩的 JSON）
# ---------------------------------------------------------------------------


def _lz4_block_decompress(source: bytes, max_output: int = 8192) -> bytes:
    """解压一个 LZ4 block（不含帧头）。"""
    output = bytearray()
    index = 0
    length = len(source)
    while index < length:
        token = source[index]
        index += 1
        literals = token >> 4
        if literals == 15:
            while True:
                extra = source[index]
                index += 1
                literals += extra
                if extra != 255:
                    break
        output += source[index : index + literals]
        index += literals
        if index >= length:
            break
        offset = source[index] | (source[index + 1] << 8)
        index += 2
        match = token & 15
        if match == 15:
            while True:
                extra = source[index]
                index += 1
                match += extra
                if extra != 255:
                    break
        match += 4
        start = len(output) - offset
        if start < 0 or len(output) + match > max_output:
            raise ValueError("LZ4 数据不合法")
        for step in range(match):
            output.append(output[start + step])
    return bytes(output)


def lz4_decompress(source: bytes) -> bytes:
    """解压 115 响应里的 LZ4 分块流（每块前 2 字节是小端块长度）。"""
    data = memoryview(source)
    output = bytearray()
    while len(data) > 2:
        size = data[0] | (data[1] << 8)
        if size == 0:
            break
        if len(data) < size + 2:
            raise ValueError("LZ4 分块长度超出数据")
        output += _lz4_block_decompress(bytes(data[2 : size + 2]))
        data = data[size + 2 :]
    return bytes(output)


def decrypt_response(content: bytes) -> dict:
    """解析 115 的响应：明文 JSON / AES 密文（可能含 LZ4）。"""
    body = content or b""
    if not body.strip():
        raise ValueError("115 返回了空响应")
    text = body.lstrip()
    if text[:1] in (b"{", b"[", b'"'):
        data = json.loads(text)
        return data if isinstance(data, dict) else {"data": data}
    # 密文是二进制，不能 strip（首尾字节可能是 0x0a / 0x20 这类空白）
    plain = aes_cbc_decrypt(body)
    try:
        data = json.loads(plain)
    except ValueError:
        data = json.loads(lz4_decompress(plain))
    return data if isinstance(data, dict) else {"data": data}
