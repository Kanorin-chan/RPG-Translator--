"""Unity games: XUnity install, the live server and its cache file."""

CACHE_POST_MAX = 1 << 20   # bytes: the live server's POST /cache body cap; the app splits under it
