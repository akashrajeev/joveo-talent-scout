"""Graph assembly. This file is the map of the whole agent.

    START -> intake -> (clarify | plan)
    clarify -> plan
    plan -> (plan_review | fetch)          plan_review is the optional second pause
    plan_review -> (plan | fetch)
    fetch -> assess -> (broaden | fan_out)
    broaden -> fetch                        at most two retries
    fan_out -> analyse_batch (xN via Send) | analyse_inline
    analyse_* -> write_brief -> END
"""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph

from . import models as scout_models
from .brain import Brain
from .config import Settings
from .models import ScoutState
from .nodes import Nodes
from .store import JsonFileStore


def allowed_checkpoint_types() -> list[tuple[str, str]]:
    """Every model in this package, for the checkpointer's msgpack allow-list.

    The checkpointer refuses to deserialise types it has not been told about, and
    a blocked type silently drops state (a completed run would lose its brief).
    Listing the package's own models keeps that strict without missing one.
    """
    return [
        ("talent_scout.models", name)
        for name, value in vars(scout_models).items()
        if isinstance(value, type)
    ]


def build_graph(settings: Settings | None = None, *, store=None, brain: Brain | None = None, checkpointer=None):
    settings = settings or Settings.from_env()
    store = store if store is not None else JsonFileStore(settings.store_path)
    brain = brain or Brain(settings)
    nodes = Nodes(settings, brain, store)

    graph = StateGraph(ScoutState)
    graph.add_node("intake", nodes.intake)
    graph.add_node("clarify", nodes.clarify)
    graph.add_node("plan", nodes.plan)
    graph.add_node("fetch", nodes.fetch)
    graph.add_node("assess", nodes.assess)
    graph.add_node("broaden", nodes.broaden)
    graph.add_node("fan_out", nodes.fan_out)
    graph.add_node("analyse_inline", nodes.analyse_inline)
    graph.add_node("analyse_batch", nodes.analyse_batch)
    graph.add_node("write_brief", nodes.write_brief)

    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake", nodes.route_after_intake, {"clarify": "clarify", "plan": "plan"}
    )
    graph.add_edge("clarify", "plan")

    if settings.review_plan:
        graph.add_node("plan_review", nodes.plan_review)
        graph.add_edge("plan", "plan_review")
        graph.add_conditional_edges(
            "plan_review", nodes.route_after_plan_review, {"plan": "plan", "fetch": "fetch"}
        )
    else:
        graph.add_edge("plan", "fetch")

    graph.add_edge("fetch", "assess")
    graph.add_conditional_edges(
        "assess", nodes.route_after_assess, {"broaden": "broaden", "fan_out": "fan_out"}
    )
    graph.add_edge("broaden", "fetch")

    graph.add_conditional_edges(
        "fan_out", nodes.route_batches, {"analyse_inline": "analyse_inline"}
    )
    graph.add_edge("analyse_inline", "write_brief")
    graph.add_edge("analyse_batch", "write_brief")
    graph.add_edge("write_brief", END)

    if checkpointer is None:
        checkpointer = MemorySaver(
            serde=JsonPlusSerializer(allowed_msgpack_modules=allowed_checkpoint_types())
        )
    return graph.compile(checkpointer=checkpointer, store=store)
