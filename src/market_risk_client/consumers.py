"""Optional research views. Never initiate a trade or change admission decisions."""

VIEWS = {
    "factor-portfolio-engine": ("risk",),
    "alpha-governor": ("market", "styles"),
    "factor-evaluation": ("styles", "market"),
    "strategy-evaluation": ("market", "industries"),
    "strategy-builder": ("market", "styles", "industries"),
    "short-alpha-admission": ("market", "risk"),
    "etf-strategy-admission": ("market", "industries"),
    "qsearch": ("market", "styles", "industries", "risk"),
    "equity-valuation-risk": ("risk", "industries"),
}


def research_view(client, project):
    names = VIEWS[project]
    result = {name: getattr(client, name).latest() for name in names}
    return {
        "release_id": client.record["id"],
        "published_at": client.record["published_at"],
        "research_only": True,
        "project": project,
        "data": result,
    }


def joint_research_view(project, *, expected_day, **kwargs):
    """Bind all requested research views to one verified daily release."""
    from . import open_joint

    clients = open_joint(expected_day=expected_day, **kwargs)
    return {key: research_view(client, project) for key, client in clients.items()}
