"""Local startup patches for the UIMP Streamlit app.

The project venvs load this module through ``uimp_legacy_route_shims.pth``.
Keep this file small and defensive: it is used only to smooth local Streamlit
hosting behavior.
"""

from __future__ import annotations


def _install_streamlit_legacy_route_shims() -> None:
    """Map stale Streamlit base paths back to the root-hosted app.

    The app used to be opened under ``/hybridaction``.  Streamlit's static
    fallback serves the SPA for unknown paths, so a browser that still has that
    route in memory can load the app bundle from a nested URL and then request
    ``/<stale-path>/_stcore/health`` or ``/<stale-path>/_stcore/host-config``.
    Those endpoints do not exist when the app is hosted at ``/``, which creates
    noisy 404s and can leave the dashboard blank.
    """

    try:
        from starlette.responses import RedirectResponse
        from starlette.routing import Mount, Route
        from streamlit.web.server.starlette import starlette_app
        from streamlit.web.server.starlette.starlette_routes import (
            create_health_routes,
            create_host_config_routes,
        )
    except Exception:
        return

    if getattr(starlette_app, "_uimp_legacy_route_shims_installed", False):
        return

    original_create_streamlit_routes = starlette_app.create_streamlit_routes
    original_create_starlette_app = starlette_app.create_starlette_app
    legacy_base_paths = (
        "hybridaction/zybTrackerStatisticsAction",
        "hybridaction",
        "zybTrackerStatisticsAction",
    )

    async def _redirect_to_root(request):
        return RedirectResponse(url="/", status_code=307)

    async def _redirect_legacy_static(request):
        asset_path = request.path_params.get("asset_path", "")
        return RedirectResponse(url=f"/static/{asset_path}", status_code=307)

    def _create_legacy_routes(runtime):
        routes = []
        for base_path in legacy_base_paths:
            routes.extend(create_health_routes(runtime, base_path))
            routes.extend(create_host_config_routes(base_path))
            routes.append(
                Route(
                    f"/{base_path}/static/{{asset_path:path}}",
                    _redirect_legacy_static,
                    methods=["GET", "HEAD"],
                )
            )
            routes.append(
                Route(f"/{base_path}", _redirect_to_root, methods=["GET", "HEAD"])
            )
            routes.append(
                Route(f"/{base_path}/", _redirect_to_root, methods=["GET", "HEAD"])
            )
            routes.append(
                Route(
                    f"/{base_path}/{{_legacy_rest:path}}",
                    _redirect_to_root,
                    methods=["GET", "HEAD"],
                )
            )
        return routes

    def _static_mount_index(routes):
        return next(
            (
                idx
                for idx, route in enumerate(routes)
                if isinstance(route, Mount) and getattr(route, "path", "") in {"", "/"}
            ),
            len(routes),
        )

    def _inject_legacy_routes(routes, runtime):
        legacy_routes = _create_legacy_routes(runtime)
        mount_idx = _static_mount_index(routes)
        return routes[:mount_idx] + legacy_routes + routes[mount_idx:]

    def _patched_create_streamlit_routes(runtime):
        routes = original_create_streamlit_routes(runtime)
        return _inject_legacy_routes(routes, runtime)

    def _patched_create_starlette_app(runtime):
        app = original_create_starlette_app(runtime)
        patched_routes = _inject_legacy_routes(list(app.routes), runtime)
        app.router.routes[:] = patched_routes
        return app

    starlette_app.create_streamlit_routes = _patched_create_streamlit_routes
    starlette_app.create_starlette_app = _patched_create_starlette_app
    try:
        from streamlit.web.server.starlette import starlette_server

        starlette_server.create_starlette_app = _patched_create_starlette_app
    except Exception:
        pass
    starlette_app._uimp_legacy_route_shims_installed = True


_install_streamlit_legacy_route_shims()
