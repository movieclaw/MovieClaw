from fastapi import Depends, FastAPI

from movieclaw_api import __version__
from movieclaw_api.api.deps import demo_guard
from movieclaw_api.api.router import api_router
from movieclaw_api.core.config import get_settings
from movieclaw_api.core.logging import configure_logging
from movieclaw_api.handlers import register_exception_handlers
from movieclaw_api.lifespan import build_lifespan
from movieclaw_api.middleware import register_middlewares


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_dir, settings.log_retention_days)

    # API 文档只在本地开发环境开放：生产部署（APP_ENV 非 local）关闭 /docs、
    # /redoc 与 openapi.json，避免向匿名访问者暴露完整接口面。公开演示站
    # （MOVIECLAW_DEMO_MODE）无论 APP_ENV 是什么都关闭——换个方式启动镜像
    # 漏设 APP_ENV 时，文档页不能跟着敞开。
    docs_enabled = settings.app_env == "local" and not settings.demo_mode

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        openapi_url=f"{settings.api_v1_prefix}/openapi.json" if docs_enabled else None,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        lifespan=build_lifespan(settings),
    )

    from movieclaw_api.api.routes.ffmpeg_relay import relay_url
    from movieclaw_api.api.routes.ffmpeg_relay import router as ffmpeg_relay_router
    from movieclaw_playback.credential_redirects import bind_ffmpeg_relay

    bind_ffmpeg_relay(
        lambda url, headers: relay_url(f"http://127.0.0.1:{settings.port}", url, headers)
    )
    app.include_router(ffmpeg_relay_router)

    register_exception_handlers(app)
    register_middlewares(app, settings)
    # 公开演示站的只读守卫（docs/design/demo-site.md）：挂在全部业务路由上，
    # 按请求实时读 MOVIECLAW_DEMO_MODE，未开启时直接放行
    app.include_router(
        api_router, prefix=settings.api_v1_prefix, dependencies=[Depends(demo_guard)]
    )
    # 插件自己的接口（/api/v1/plugins/<条目 id>/...，docs/design/plugin-phase2b.md §8）：插件挂载时
    # 按区注入鉴权，宿主路由器本身不带路由。必须挂在应用顶层、与 api_router 并列：FastAPI 的路由
    # 版本逐层向上累加，嵌在 api_router 里时插件每挂 / 摘一次，上层就要为全部业务路由重建生效
    # 上下文（本机约 1.5 秒，在事件循环上）；并列时只重建插件这一小块
    from movieclaw_api.api.routes.plugin_web import router as plugin_web_router
    from movieclaw_api.services.plugin_routes import host_router as plugin_routes_host

    # 插件网页的静态托管（/api/v1/plugins/<id>/web/...，docs/design/plugin-web-pages.md §3）
    # 须先于插件路由挂载：同一前缀下由它先命中
    app.include_router(
        plugin_web_router, prefix=settings.api_v1_prefix, dependencies=[Depends(demo_guard)]
    )
    app.include_router(
        plugin_routes_host, prefix=settings.api_v1_prefix, dependencies=[Depends(demo_guard)]
    )

    # Jellyfin 兼容播放接口（docs/design/jellyfin-compat.md）：根路径命名空间，
    # 不进业务 OpenAPI，自带 token 体系与错误形态
    from movieclaw_jellyfin.router import register as register_jellyfin

    register_jellyfin(app)

    # MCP 服务端点（docs/design/mcp-server.md）：同样是根路径命名空间，
    # 自带令牌体系与 JSON-RPC 错误形态，不进业务 OpenAPI（也就不会变成 CLI 命令）
    from movieclaw_mcp import register as register_mcp

    register_mcp(app)
    # 这是产品应用：路由与构建期导出的基线 spec 同源，规格指纹可以直接取基线（spec_state.py）
    from movieclaw_api.spec_state import mark_baseline_app

    mark_baseline_app(app)
    return app
