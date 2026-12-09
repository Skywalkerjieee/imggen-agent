from types import SimpleNamespace


def fake_app(graph, **state):
    """Expose the graph lookup contract used by the API routes."""
    state.setdefault("graph_for_user", lambda _user_id: graph)
    state.setdefault("agent_graph", graph)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))
