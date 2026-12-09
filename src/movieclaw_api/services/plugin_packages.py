"""插件包的安装、批准、升级、回滚、卸载（docs/design/plugin-phase3.md §3，C5）。

上传只校验并放进「待批准」区；用户看过插件申请的权限、点了批准才真正安装，并在运行中当场挂载。
新版本激活失败，或在宽限期内反复崩溃，自动回到上一版（首次安装则不留安装记录），坏版本打标记；
卸载默认保留插件数据（含签名密钥），「连同数据删除」须显式选择。
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Any

from movieclaw_api.i18n import t
from movieclaw_api.i18n.metadata import localized_text
from movieclaw_api.i18n.stored import (
    exception_reference,
    keyed_error,
    reference,
    render_value,
    source_render,
)
from movieclaw_api.plugins import packages as pkg
from movieclaw_kernel import Kernel, State

logger = logging.getLogger("movieclaw_api.plugin_packages")

#: 新版本挂上后观察多久：这段时间里失败或崩溃成循环就自动回滚
GRACE_SECONDS = 120.0
GRACE_POLL = 2.0
NOTICE_PREFIX = "plugin-package:"
#: 回滚通知「去处理」落到插件管理页（设置 → 插件 → 已安装）
MANAGE_HREF = "/settings/plugins"


def _reserved(kernel: Kernel, settings: object) -> set[str]:
    """不能被插件包占用的条目 id：内置插件与本地插件。

    随带的插件包（plugins/bundled.py）不在其列：装同 id 的插件包就是替换它。
    """
    from movieclaw_api.plugins.local import local_specs
    from movieclaw_api.plugins.manifest import BUILTIN_MANIFEST

    return {e.id for e in BUILTIN_MANIFEST} | {s.id for s in local_specs(settings)}


async def _restore_bundled(kernel: Kernel, settings: object, entry_id: str) -> None:
    """插件包卸下后，同 id 的随带插件包回来（plugin-channels.md §7）；随带包已被卸载的不回来，
    已被停用的回来后照旧停用（plugin-strm-prefetch.md §1）。"""
    from movieclaw_api.plugins.bundled import bundled, canonical, entry
    from movieclaw_api.services import plugin_switches

    package = bundled().get(canonical(entry_id))
    if package is None or kernel.fiber(package.id) is not None:
        return
    switches = plugin_switches.read_switches(settings)
    if package.id in switches.removed:
        return
    fiber = await kernel.mount(entry(package))
    if package.id in switches.disabled:
        await kernel.disable(package.id, source=plugin_switches.SOURCE)
    logger.info("随带插件包 %s 已恢复（%s）", package.id, fiber.state.value)


def _operations() -> set[str]:
    from movieclaw_api.services.host_ops import _operation_index

    return set(_operation_index())


_AGENT_TIERS = {
    "none": "plugins.package.agentNone",
    "mclaw": "plugins.package.agentMclaw",
    "full": "plugins.package.agentFull",
}


def operation_details(patterns: list[str]) -> list[dict[str, Any]]:
    """宿主操作 → 给人看的说明（管理页的批准抽屉逐项列出，危险操作标红）。"""
    from movieclaw_api.services.host_ops import _operation_index
    from movieclaw_sdk.agent import PERMISSION_PREFIX

    index = _operation_index()
    details: list[dict[str, Any]] = []
    for pattern in patterns:
        if pattern.startswith(PERMISSION_PREFIX):
            tier = pattern[len(PERMISSION_PREFIX) :]
            details.append(
                {
                    "id": pattern,
                    "summary": t(
                        "plugins.package.agentSummary",
                        tier=t(_AGENT_TIERS[tier]) if tier in _AGENT_TIERS else tier,
                    ),
                    "dangerous": True,
                }
            )
            continue
        if pattern.endswith(".*"):
            details.append(
                {
                    "id": pattern,
                    "summary": t("plugins.package.domainSummary", domain=pattern[:-2]),
                    "dangerous": False,
                }
            )
            continue
        op = index.get(pattern)
        details.append(
            {
                "id": pattern,
                "summary": (op.summary if op is not None else "") or pattern,
                "dangerous": bool(op is not None and op.dangerous),
            }
        )
    return details


def _view(
    manifest: pkg.Manifest, current: pkg.Installed | None, lock: Any, path: Any = None
) -> dict[str, Any]:
    from movieclaw_api.services import plugin_deps, plugin_web

    plugin = manifest.plugin
    approved = set(current.operations) if current else set()
    approved_paths = [dict(p) for p in current.paths] if current else []
    paths = [dict(p) for p in manifest.permissions.paths]
    approved_callbacks = current.callbacks if current else []
    return {
        "id": plugin.id,
        "title": localized_text(plugin.title, plugin.title_localized),
        "version": plugin.version,
        "description": localized_text(plugin.description, plugin.description_localized),
        "runtime": plugin.runtime,
        # 入口模块；留空 = 没有后端代码（只带网页 / 主题）
        "entry": plugin.entry,
        "operations": manifest.permissions.operations,
        "new_operations": [op for op in manifest.permissions.operations if op not in approved],
        "operation_details": operation_details(manifest.permissions.operations),
        "paths": paths,
        "new_paths": [p for p in paths if p not in approved_paths],
        "callbacks": list(manifest.permissions.callbacks),
        "new_callbacks": [c for c in manifest.permissions.callbacks if c not in approved_callbacks],
        **_event_view(manifest),
        "requires": manifest.requires,
        "installed_version": current.version if current else None,
        "replaces_builtin": _replaces_builtin(plugin.id),
        "dependencies": plugin_deps.view(lock, current.dependencies if current else None),
        "dependency_progress": plugin_deps.progress(plugin.id) if lock is not None else None,
        # 带网页：批准页预览侧边栏入口，并须单独同意授信运行（plugin-web-pages.md §5）
        "web": plugin_web.pending_preview(
            path, plugin.id, localized_text(plugin.title, plugin.title_localized)
        )
        if path
        else None,
        # 主题：批准页预览选择卡；带外框组件的须单独同意（theme-plugins.md §4.6）
        "theme": _theme_preview(manifest, path),
    }


def _theme_preview(manifest: pkg.Manifest, path: Any) -> dict[str, Any] | None:
    theme = manifest.theme
    if theme is None:
        return None
    return {
        "label": localized_text(theme.label, theme.label_localized),
        "description": localized_text(theme.description, theme.description_localized),
        "preview": {"bg": theme.preview.bg, "accent": theme.preview.accent},
        "layout": theme.layout,
        "glass": theme.glass,
        "has_code": bool(path) and (path / pkg.THEME_JS).is_file(),
    }


def _pending_lock(manifest: pkg.Manifest, path: Any) -> Any:
    try:
        return pkg.read_lock(manifest, path)
    except pkg.PackageError:  # 上传时校验过；主程序升级后与新自带的包重名，批准时再报
        return None


def _event_view(manifest: pkg.Manifest) -> dict[str, Any]:
    """批准页要给用户看的：会发出的事件、会通知谁通知什么、要订阅的敏感事件。"""
    try:
        events, notifications, sensitive = manifest.declarations()
    except Exception:  # noqa: BLE001 -- 不合规的上传时就拒了，这里兜底
        return {}
    audiences = {
        "admins": t("plugins.package.audienceAdmins"),
        "member": t("plugins.package.audienceMember"),
        "media": t("plugins.package.audienceMedia"),
    }
    return {
        "events": [{"name": name, "title": title} for name, title in events.items()],
        "notifications": [
            {
                "event": n.event,
                "title": n.title,
                "body": n.body,
                "audience": n.audience,
                "audience_label": audiences[n.audience.partition(":")[0]],
                "reaches_members": n.reaches_members,
                "default": n.default,
            }
            for n in notifications
        ],
        "sensitive_events": list(sensitive),
        "notifies_members": any(n.reaches_members for n in notifications),
    }


async def _forget_events(entry_id: str) -> None:
    """卸载：撤下插件的事件声明，删掉每个人对它的通知开关。"""
    from movieclaw_api.services import plugin_events

    plugin_events.forget(entry_id)
    try:
        from sqlmodel import select

        from movieclaw_db.engine import get_database
        from movieclaw_db.models import PushPreference

        prefix = f"{entry_id}."
        async with get_database().session() as session:
            rows = (await session.execute(select(PushPreference))).scalars().all()
            for row in rows:
                if isinstance(row.events, dict) and any(k.startswith(prefix) for k in row.events):
                    row.events = {k: v for k, v in row.events.items() if not k.startswith(prefix)}
                    session.add(row)
            await session.commit()
    except Exception:  # noqa: BLE001 -- 清理偏好失败不影响卸载
        logger.warning("清理插件 %s 的通知开关失败", entry_id, exc_info=True)


def _replaces_builtin(entry_id: str) -> bool:
    from movieclaw_api.plugins.bundled import bundled_ids, canonical

    return canonical(entry_id) in bundled_ids()


class PackageManager:
    """一个应用实例一份（挂在 ``app.state`` 上）：串行化安装操作、持有宽限期观察任务。"""

    def __init__(self, kernel: Kernel, settings: object) -> None:
        self._kernel = kernel
        self.kernel = kernel
        self._settings = settings
        self._lock = asyncio.Lock()
        self._watches: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------ 查看
    def overview(self) -> dict[str, Any]:
        packages = pkg.installed(self._settings)
        rows = []
        for item in packages.values():
            fiber = self._kernel.fiber(item.id)
            manifest = pkg.read_manifest(pkg.version_dir(self._settings, item.id, item.version))
            rows.append(
                {
                    "id": item.id,
                    "title": localized_text(item.title, manifest.plugin.title_localized)
                    if manifest
                    else item.title,
                    "version": item.version,
                    "runtime": item.runtime,
                    "operations": item.operations,
                    "operation_details": operation_details(item.operations),
                    "paths": item.paths,
                    "callbacks": item.callbacks,
                    "previous_version": (item.previous or {}).get("version"),
                    "bad_versions": item.bad,
                    "state": fiber.state.value if fiber else "unloaded",
                    "error": fiber.error if fiber else None,
                    "watching": item.id in self._watches,
                    "replaces_builtin": _replaces_builtin(item.id),
                    "dependencies": _installed_dependencies(item),
                    "web": item.web,
                }
            )
        waiting = [
            _view(
                manifest,
                packages.get(manifest.plugin.id),
                _pending_lock(manifest, path),
                path,
            )
            for manifest, path in pkg.pending(self._settings)
        ]
        return {"installed": rows, "pending": waiting}

    # ------------------------------------------------------------------ 上传
    async def upload(self, data: bytes) -> dict[str, Any]:
        """校验并放进待批准区；同一条目已有待批准的包会被替换。"""
        manifest, archive = pkg.read_archive(data)
        lock = pkg.read_lock(manifest, archive)
        packages = pkg.installed(self._settings)
        current = packages.get(manifest.plugin.id)
        if current is None and pkg.is_legacy_id(manifest.plugin.id):
            raise keyed_error(
                pkg.PackageError,
                "plugins.package.legacyId",
                id=manifest.plugin.id,
                rule=reference("plugins.package.idRule"),
            )
        reserved = _reserved(self._kernel, self._settings)
        pkg.check_compat(manifest, reserved=reserved, operations=_operations())
        if current is not None and current.version == manifest.plugin.version:
            raise keyed_error(
                pkg.PackageError,
                "plugins.package.alreadyInstalled",
                title=manifest.plugin.title,
                version=current.version,
            )
        async with self._lock:
            base = pkg.root(self._settings) / manifest.plugin.id
            for stale in base.glob("*.pending") if base.is_dir() else ():
                shutil.rmtree(stale, ignore_errors=True)
            target = pkg.pending_dir(self._settings, manifest.plugin.id, manifest.plugin.version)
            await asyncio.to_thread(pkg.extract, archive, target)
        logger.info("插件包 %s v%s 已上传，等待批准", manifest.plugin.id, manifest.plugin.version)
        return _view(manifest, current, lock, target)

    async def set_web(self, entry_id: str, consent: dict[str, Any] | None) -> None:
        """改插件网页的同意（加不加侧边栏、成员能不能看到）；``None`` = 撤销。"""
        async with self._lock:
            packages = pkg.installed(self._settings)
            record = packages.get(entry_id)
            if record is None:
                raise keyed_error(LookupError, "plugins.package.notInstalled", id=entry_id)
            record.web = consent
            pkg.save(self._settings, packages)

    async def discard(self, entry_id: str) -> None:
        async with self._lock:
            found = [p for m, p in pkg.pending(self._settings) if m.plugin.id == entry_id]
            if not found:
                raise keyed_error(LookupError, "plugins.package.noPending", id=entry_id)
            for path in found:
                shutil.rmtree(path, ignore_errors=True)

    # ------------------------------------------------------------------ 批准
    async def approve(
        self,
        entry_id: str,
        version: str,
        *,
        operations: list[str],
        allow_inline: bool,
        paths: list[dict[str, str]] | None = None,
        allow_member_notifications: bool = False,
        dependencies: str | None = None,
        allow_web: bool = False,
        web_nav: bool = True,
        web_members: bool = False,
        allow_theme: bool = False,
    ) -> dict[str, Any]:
        """用户批准：安装并当场挂载；激活失败自动回滚。返回挂载结果。

        ``dependencies`` 是用户同意的依赖锁文件哈希：锁文件比已安装版本的变了（或首次安装）
        就必须给，且须与包里的一致。
        """
        async with self._lock:
            path = pkg.pending_dir(self._settings, entry_id, version)
            match = [m for m, p in pkg.pending(self._settings) if p == path]
            if not match:
                raise keyed_error(
                    LookupError, "plugins.package.noPendingVersion", id=entry_id, version=version
                )
            manifest = match[0]
            requested = manifest.permissions.operations
            if sorted(set(operations)) != sorted(set(requested)):
                raise keyed_error(
                    pkg.PackageError,
                    "plugins.package.operationsMismatch",
                    requested={"message_list": requested, "separator_key": "common.list.separator"}
                    if requested
                    else reference("plugins.package.noOperations"),
                )
            requested_paths = [dict(p) for p in manifest.permissions.paths]
            given = [{"path": p["path"], "mode": p.get("mode", "read")} for p in paths or []]
            want = [{"path": p["path"], "mode": p.get("mode", "read")} for p in requested_paths]
            if sorted(map(str, given)) != sorted(map(str, want)):
                raise keyed_error(
                    pkg.PackageError,
                    "plugins.package.pathsMismatch",
                    requested={
                        "message_list": [
                            reference("plugins.package.pathGrant", path=p["path"], mode=p["mode"])
                            for p in want
                        ],
                        "separator_key": "common.list.separator",
                    }
                    if want
                    else reference("plugins.package.noPaths"),
                )
            if manifest.plugin.runtime == "inline" and not allow_inline:
                raise keyed_error(pkg.PackageError, "plugins.package.inlineConsent")
            if manifest.notifies_members and not allow_member_notifications:
                raise keyed_error(pkg.PackageError, "plugins.package.memberNotifyConsent")
            from movieclaw_api.services import plugin_web

            has_web = plugin_web.has_web(path)
            if has_web and not allow_web:
                raise keyed_error(pkg.PackageError, "plugins.package.webConsent")
            if manifest.theme is not None and (path / pkg.THEME_JS).is_file() and not allow_theme:
                raise keyed_error(pkg.PackageError, "plugins.package.themeShellConsent")
            lock = pkg.read_lock(manifest, path)
            current = pkg.installed(self._settings).get(entry_id)
            _check_dependency_consent(lock, current, dependencies)
            # 重新检查一遍：上传之后内置插件 / 本地插件 / 契约可能变了
            pkg.check_compat(
                manifest,
                reserved=_reserved(self._kernel, self._settings),
                operations=_operations(),
            )
            if lock is not None:
                await self._install_dependencies(entry_id, path, manifest)
            packages = pkg.installed(self._settings)
            current = packages.get(entry_id)
            target = pkg.version_dir(self._settings, entry_id, version)
            if target.exists():
                shutil.rmtree(target)
            path.rename(target)
            record = pkg.Installed(
                id=entry_id,
                version=version,
                title=manifest.plugin.title,
                entry=manifest.plugin.entry,
                runtime=manifest.plugin.runtime,
                command=manifest.plugin.command,
                operations=list(requested),
                paths=requested_paths,
                callbacks=list(manifest.permissions.callbacks),
                events=[dict(e) for e in manifest.events],
                notifications=[dict(n) for n in manifest.notifications],
                sensitive=list(manifest.permissions.events),
                members_allowed=manifest.notifies_members,
                dependencies=pkg.lock_record(manifest, lock),
                web=(
                    plugin_web.Consent(nav=web_nav, members=web_members).record()
                    if has_web
                    else None
                ),
                previous=current.snapshot() if current else None,
                bad=[v for v in (current.bad if current else []) if v != version],
                installed_at=pkg.now(),
            )
            packages[entry_id] = record
            pkg.save(self._settings, packages)
            state, error = await self._activate(record)
            if state != State.ACTIVE.value:
                error = error or reference("plugins.package.activationState", state=state)
                await self._roll_back(entry_id, version, error)
                return {
                    "status": "rolled_back",
                    "error": render_value(error),
                    **self._status(entry_id),
                }
            self._prune(entry_id)
            self._watch(entry_id, version)
            await _resolve_notice(entry_id)
            logger.info("插件包 %s v%s 已安装并运行", entry_id, version)
            return {"status": "active", "error": None, **self._status(entry_id)}

    async def _install_dependencies(self, entry_id: str, path: Any, manifest: pkg.Manifest) -> None:
        """批准后、挂载前装依赖（从待批准目录装：失败时旧版本照常运行，待批准的包留着重试）。"""
        from movieclaw_api.services import plugin_deps

        assert manifest.dependencies is not None
        try:
            await plugin_deps.install(self._settings, entry_id, path, manifest.dependencies.lock)
        except plugin_deps.DependencyError as exc:
            raise keyed_error(
                pkg.PackageError,
                "plugins.package.dependencyInstallFailed",
                error=exception_reference(exc),
            ) from exc

    async def retry_dependencies(self, entry_id: str) -> dict[str, Any]:
        """已安装的插件依赖没装好（启动时补装失败）：再装一次，装好就挂载。"""
        from movieclaw_api.services import plugin_deps

        async with self._lock:
            record = pkg.installed(self._settings).get(entry_id)
            if record is None:
                raise keyed_error(LookupError, "plugins.package.notInstalled", id=entry_id)
            if not record.dependencies:
                raise keyed_error(
                    pkg.PackageError, "plugins.package.noDependencies", title=record.title
                )
            try:
                await plugin_deps.install(
                    self._settings,
                    entry_id,
                    pkg.version_dir(self._settings, entry_id, record.version),
                    record.dependencies["lock"],
                )
            except plugin_deps.DependencyError as exc:
                raise keyed_error(
                    pkg.PackageError,
                    "plugins.package.dependencyRetryFailed",
                    error=exception_reference(exc),
                ) from exc
            state, error = await self._activate(record)
            return {"status": state, "error": error, **self._status(entry_id)}

    async def _activate(self, record: pkg.Installed) -> tuple[str, str | None]:
        from movieclaw_api.plugins.keys import HOST_OPS, PLUGIN_FILES
        from movieclaw_api.services.plugin_files import parse_grants

        host = self._kernel.service(HOST_OPS)
        if host is not None:
            host.configure(record.id, grants=record.operations)
        files = self._kernel.service(PLUGIN_FILES)
        if files is not None:
            files.configure(record.id, parse_grants(record.paths))
        if self._kernel.fiber(record.id) is not None:
            await self._kernel.unmount(record.id)
        from movieclaw_api.plugins.bundled import canonical

        # 旧 id 的替换包（如 channel.weixin）顶替的是改名后的随带条目（weixin-channel）
        replaced = canonical(record.id)
        if replaced != record.id and self._kernel.fiber(replaced) is not None:
            await self._kernel.unmount(replaced)
        fiber = await self._kernel.mount(pkg.entry_for(self._settings, record))
        if fiber.state is State.PENDING and not fiber.error:
            waits = self._kernel.describe(fiber)["blocked_by"]
            if waits:
                detail = "、".join(f"{w['key']}（{w['reason']}）" for w in waits)
                return fiber.state.value, reference(
                    "plugins.package.waitingServices", detail=detail
                )
        return fiber.state.value, fiber.error

    def _status(self, entry_id: str) -> dict[str, Any]:
        record = pkg.installed(self._settings).get(entry_id)
        fiber = self._kernel.fiber(entry_id)
        return {
            "version": record.version if record else None,
            "state": fiber.state.value if fiber else "unloaded",
        }

    def _prune(self, entry_id: str) -> None:
        """只留当前版与上一版（依赖目录同样只留它们引用的）。"""
        from movieclaw_api.services import plugin_deps

        plugin_deps.prune(self._settings, pkg.installed(self._settings))
        record = pkg.installed(self._settings)[entry_id]
        keep = {record.version, (record.previous or {}).get("version")}
        base = pkg.root(self._settings) / entry_id
        for path in base.iterdir():
            if path.is_dir() and not path.name.endswith(".pending") and path.name not in keep:
                shutil.rmtree(path, ignore_errors=True)

    # ------------------------------------------------------------------ 回滚
    async def _roll_back(self, entry_id: str, failed: str, reason: str | dict) -> None:
        """新版本不行：回到上一版；首次安装则撤掉安装记录。坏版本打标记、删目录。"""
        packages = pkg.installed(self._settings)
        record = packages.get(entry_id)
        if record is None:
            return
        if self._kernel.fiber(entry_id) is not None:
            await self._kernel.unmount(entry_id)
        shutil.rmtree(pkg.version_dir(self._settings, entry_id, failed), ignore_errors=True)
        previous = record.previous
        if previous and pkg.version_dir(self._settings, entry_id, previous["version"]).is_dir():
            restored = pkg.Installed(
                id=entry_id,
                **previous,
                previous=None,
                bad=sorted({*record.bad, failed}),
                installed_at=pkg.now(),
            )
            packages[entry_id] = restored
            pkg.save(self._settings, packages)
            await self._activate(restored)
            message = reference(
                "plugins.package.rolledBackTo",
                failed=failed,
                reason=reason,
                version=restored.version,
            )
        else:
            packages.pop(entry_id)
            pkg.save(self._settings, packages)
            await _restore_bundled(self._kernel, self._settings, entry_id)
            message = reference("plugins.package.installReverted", failed=failed, reason=reason)
        logger.error("插件包 %s：%s", entry_id, source_render(message))
        await _notice(entry_id, record.title, message)

    async def rollback(self, entry_id: str) -> dict[str, Any]:
        """用户手动回到上一版（上一版成为当前版，原当前版成为上一版）。"""
        async with self._lock:
            packages = pkg.installed(self._settings)
            record = packages.get(entry_id)
            if record is None:
                raise keyed_error(LookupError, "plugins.package.notInstalled", id=entry_id)
            previous = record.previous
            if (
                not previous
                or not pkg.version_dir(self._settings, entry_id, previous["version"]).is_dir()
            ):
                raise keyed_error(pkg.PackageError, "plugins.package.noPrevious")
            self._cancel_watch(entry_id)
            swapped = pkg.Installed(
                id=entry_id,
                **previous,
                previous=record.snapshot(),
                bad=record.bad,
                installed_at=pkg.now(),
            )
            packages[entry_id] = swapped
            pkg.save(self._settings, packages)
            state, error = await self._activate(swapped)
            if state == State.ACTIVE.value:
                await _resolve_notice(entry_id)
            return {"status": state, "error": error, **self._status(entry_id)}

    # ------------------------------------------------------------------ 卸载
    async def uninstall(self, entry_id: str, *, purge_data: bool) -> dict[str, Any]:
        async with self._lock:
            packages = pkg.installed(self._settings)
            if entry_id not in packages:
                raise keyed_error(LookupError, "plugins.package.notInstalled", id=entry_id)
            self._cancel_watch(entry_id)
            from movieclaw_api.services.plugin_switches import cancel_plugin_jobs, forget

            await cancel_plugin_jobs(
                self._kernel, entry_id, reason_key="plugins.package.uninstalled"
            )
            if self._kernel.fiber(entry_id) is not None:
                await self._kernel.unmount(entry_id)
            if not _replaces_builtin(entry_id):
                forget(self._settings, entry_id)
            packages.pop(entry_id)
            pkg.save(self._settings, packages)
            shutil.rmtree(pkg.root(self._settings) / entry_id, ignore_errors=True)
            from movieclaw_api.services import plugin_deps, plugin_runtime

            plugin_deps.forget(entry_id)
            plugin_runtime.dependency_paths.pop(entry_id, None)
            plugin_deps.prune(self._settings, packages)
            from movieclaw_api.services.plugin_callbacks import get_service

            callbacks = get_service()
            if callbacks is not None:
                # 回调地址随插件一起作废：卸载后外部平台再调进来一律 404
                await callbacks.revoke_all(entry_id)
            if purge_data:
                from movieclaw_api.services.drives.path_cache import DrivePathCacheService

                cache = DrivePathCacheService(
                    getattr(self._settings, "data_dir", "./data") or "./data"
                )
                await cache.purge(entry_id)
            await _restore_bundled(self._kernel, self._settings, entry_id)
            await _forget_events(entry_id)
            purged = 0
            if purge_data:
                from movieclaw_api.plugins.keys import PLUGIN_DATA

                service = self._kernel.service(PLUGIN_DATA)
                if service is not None:
                    purged = await service.purge(entry_id)
            await _resolve_notice(entry_id)
            logger.info("插件包 %s 已卸载（删除数据 %d 行）", entry_id, purged)
            return {"purged_rows": purged}

    # ------------------------------------------------------------------ 宽限期
    def _watch(self, entry_id: str, version: str) -> None:
        self._cancel_watch(entry_id)
        task = asyncio.get_running_loop().create_task(
            self._grace(entry_id, version), name=f"plugin-package-grace:{entry_id}"
        )
        self._watches[entry_id] = task
        task.add_done_callback(lambda _t: self._watches.pop(entry_id, None))

    def _cancel_watch(self, entry_id: str) -> None:
        task = self._watches.pop(entry_id, None)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _grace(self, entry_id: str, version: str) -> None:
        """新版本挂上后的宽限期：失败、或进程崩溃到放弃重启，就自动回滚。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + GRACE_SECONDS
        while loop.time() < deadline:
            await asyncio.sleep(GRACE_POLL)
            fiber = self._kernel.fiber(entry_id)
            record = pkg.installed(self._settings).get(entry_id)
            if fiber is None or record is None or record.version != version:
                return
            # i18n-ignore: matches the kernel's own crash-loop note
            crashed = fiber.stats.last_error and "已停止重启" in fiber.stats.last_error
            if fiber.state is State.FAILED or crashed:
                async with self._lock:
                    await self._roll_back(
                        entry_id,
                        version,
                        fiber.error
                        or fiber.stats.last_error
                        or reference("plugins.package.runFailed"),
                    )
                return

    async def close(self) -> None:
        for task in list(self._watches.values()):
            task.cancel()
        await asyncio.gather(*self._watches.values(), return_exceptions=True)


def _installed_dependencies(record: pkg.Installed) -> dict[str, Any] | None:
    from movieclaw_api.services import plugin_deps

    if not record.dependencies:
        return None
    return {
        "packages": [f"{p['name']} {p['version']}" for p in record.dependencies["packages"]],
        "progress": plugin_deps.progress(record.id),
    }


def _check_dependency_consent(lock: Any, current: pkg.Installed | None, given: str | None) -> None:
    from movieclaw_api.services import plugin_deps

    found = plugin_deps.view(lock, current.dependencies if current else None)
    if found is None or not found["needs_consent"] or given == lock.digest:
        return
    changes = ""
    if current is not None and current.dependencies:
        added = [f"{r['name']} {r['version']}" for r in found["packages"] if r["change"] == "added"]
        changed = [
            f"{r['name']} {r['previous_version']} → {r['version']}"
            for r in found["packages"]
            if r["change"] == "changed"
        ]
        parts = [
            reference(key, items={"message_list": items, "separator_key": "common.list.separator"})
            for key, items in (
                ("plugins.package.dependencyAdded", added),
                ("plugins.package.dependencyChanged", changed),
                ("plugins.package.dependencyRemoved", found["removed"]),
            )
            if items
        ]
        changes = reference(
            "plugins.package.dependencyChanges",
            parts={"message_list": parts, "separator_key": "common.list.issueSeparator"},
        )
    raise keyed_error(
        pkg.PackageError,
        "plugins.package.dependencyConsent",
        changes=changes,
        summary=plugin_deps.summary_reference(found),
        digest=lock.digest,
    )


async def _notice(entry_id: str, title: str, message: dict) -> None:
    from movieclaw_api.services.system_notice import upsert_notice
    from movieclaw_db.engine import get_database
    from movieclaw_db.models import NoticeSeverity

    try:
        async with get_database().session() as session:
            await upsert_notice(
                session,
                dedupe_key=f"{NOTICE_PREFIX}{entry_id}",
                severity=NoticeSeverity.WARNING,
                source="plugin",
                title_key="notify.pluginRollback.title",
                message_key=message["message_key"],
                message_params={"title": title, **message["params"]},
                payload={"entry_id": entry_id, "action_href": MANAGE_HREF},
            )
    except Exception:  # noqa: BLE001 -- 通知写不进去不影响回滚本身
        logger.exception("插件包回滚通知写入失败")


async def _resolve_notice(entry_id: str) -> None:
    """回滚过的问题已经翻篇（新版本跑起来了、手动换了版本、卸载了）：消退那条通知。"""
    from movieclaw_api.services.system_notice import resolve_notices
    from movieclaw_db.engine import get_database

    try:
        async with get_database().session() as session:
            await resolve_notices(session, dedupe_key=f"{NOTICE_PREFIX}{entry_id}")
    except Exception:  # noqa: BLE001 -- 消退失败不影响安装 / 卸载本身
        logger.exception("插件包通知消退失败")
