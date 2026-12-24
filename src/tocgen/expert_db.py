"""Local, incremental OCR knowledge store. No GPU runtime is imported here."""

# Keep the original imported names and private helpers available to legacy callers.
from .expert import *
from .expert.cards import ctypes, os
from .expert.ingest import SequenceMatcher, hashlib, qa_profiles, re
from .expert.qa_review import Counter, defaultdict
from .expert.schema import Path, contextmanager, datetime, json, paths, sqlite3
from .expert.schema import _title, _parse_json_safe
from .expert.ingest import (
    _unit_id, _is_answer_book, _norm_label, _detect_unit_markers, _cluster_visual_rows,
    _split_item_atoms, _parse_unit_meta, _append_region, _iter_profile_lines,
    _extract_block_units_profiled, _extract_block_units,
)
from .expert.qa_review import (
    _unit_row, _load_book_reviews, _lookup_review, _derive_review_item,
)
from .expert.cards import _alive, _card
from .expert.chunks import (
    _chunk_id, _row_to_chunk, _empty_chunk_summary, _accumulate_chunk_summary,
    _book_chunk_summary_conn, _renumber_block_chunks, _load_block_chunk_context,
    _validate_bbox_norm, _renumber_block_chunks_by_pos, _chunk_response_for_id,
    _detach_atoms_from_other_chunks,
)


def _install_patch_forwarding():
    """Keep legacy attribute patches visible to functions in the split modules."""
    import sys
    from types import ModuleType

    from . import expert
    from .expert import cards, chunks, ingest, qa_review, schema

    facade = sys.modules[__name__]
    modules = (expert, schema, ingest, qa_review, cards, chunks)
    # Record both definitions and imported aliases before any patch can remove them.
    bindings = {
        name: tuple(module for module in modules if name in vars(module))
        for name in vars(facade) if not name.startswith('__')
    }

    class ExpertDB(ModuleType):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            for module in bindings.get(name, ()):
                setattr(module, name, value)

        def __delattr__(self, name):
            super().__delattr__(name)
            for module in bindings.get(name, ()):
                delattr(module, name)

    facade.__class__ = ExpertDB


_install_patch_forwarding()
del _install_patch_forwarding
