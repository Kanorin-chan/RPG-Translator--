# -*- coding: utf-8 -*-
"""The one object JS calls (window.pywebview.api.<method>): every api_*.py mixin on one shared
core. Api(bus, dialogs, *, jobs=None, running=None, live=None)."""
from rpgt.web.api_base import ApiBase, ApiError, Dialogs  # noqa: F401  (public names)
from rpgt.web.api_helper import HelperApi
from rpgt.web.api_library import LibraryApi
from rpgt.web.api_live import LiveApi
from rpgt.web.api_mtool import MToolApi
from rpgt.web.api_project import ProjectApi
from rpgt.web.api_providers import ProvidersApi
from rpgt.web.api_review import ReviewApi
from rpgt.web.api_unity import UnityApi
from rpgt.web.api_words import WordsApi


class Api(LibraryApi, ProjectApi, ReviewApi, ProvidersApi, UnityApi, MToolApi, LiveApi, WordsApi,
          HelperApi):
    """Add each new mixin (all subclass ApiBase) to the bases."""
