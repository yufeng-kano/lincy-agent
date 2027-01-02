from lincy.llm.schema import Message
from lincy.session.debug_store import SessionDebugStore


def test_render_cache_round_trips_unicode_line_separators(tmp_path):
    store = SessionDebugStore(tmp_path, "s1")
    rendered = [Message(role="user", content="a\u2028b"), Message(role="assistant", content="ok")]
    store.write_render_cache(rendered, "fp")

    assert store.load_render_cache("fp") == rendered
