"""Compatibility shim: data table engine moved to `app.storage.data_tables`."""
from app.storage.data_tables import *  # noqa: F401,F403
from app.storage.data_tables import (  # noqa: F401
    _field_by_identifier,
    _item_display_label,
    _normalize_link_ids,
)
