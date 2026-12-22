# -*- coding: utf-8 -*-
"""Api mixin: the live XUnity server (rpgt.web.livesrv.LiveServer) the app owns."""
from rpgt import project_ops, providers
from rpgt.web.api_base import ApiBase, ApiError


class LiveApi(ApiBase):
    def live_status(self) -> dict:
        return self._live.status() if self._live is not None else {"running": False}

    def live_start(self) -> dict:
        if self._live is None:
            raise ApiError("The live server is not available")
        return self._live.start()

    def live_stop(self) -> None:
        if self._live is not None:
            self._live.stop()

    # ---------------------------------------------------------------- app.py only (not JS)
    def _live_provider_id(self):
        """The provider the live server answers with: the one translate runs use."""
        with self._lock:
            settings = dict(self._settings)
        prov = project_ops.default_provider(settings, providers.load_providers())
        return prov["id"] if prov else None

    def _live_autostart(self) -> bool:
        """At app start: start the live server when Settings say so."""
        with self._lock:
            want = bool(self._settings.get("live_server_autostart", True))
        if want and self._live is not None:
            self._live.start()
            return True
        return False
