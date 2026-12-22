"""Step 6: decide which models to try, and in which order."""

from gateway.providers.catalog import Model, ModelCatalog, NoModelAvailable
from gateway.routing.policies import BestQualityPolicy, CheapestPolicy, FastestPolicy
from gateway.routing.stats import ModelStats
from gateway.settings.team_settings import Route, Team


class Router:
    def __init__(self, catalog: ModelCatalog, stats: ModelStats):
        self._catalog = catalog
        self._cheapest = CheapestPolicy(stats)
        self._policies = {
            "cheapest": self._cheapest,
            "fastest": FastestPolicy(stats),
            "best": BestQualityPolicy(),
        }

    def order(self, team: Team, body: dict) -> tuple[Route, list[Model]]:
        """The 'model' in a request can be a route name, a real model name, or anything else, such as 'auto'."""
        requested = body.get("model") or "auto"
        route = team.find_route(requested)
        models = [model for model in self._catalog.models if route.allows(model.id) and _can_handle(model, body)]
        if not models:
            raise NoModelAvailable

        # Sort by price first. The second sort keeps that order for models with equal scores.
        models.sort(key=lambda model: self._cheapest.score(model, body))
        models.sort(key=lambda model: self._policies[route.policy].score(model, body))
        # If the client named a real model, it goes first and the others are its backup.
        models.sort(key=lambda model: model.name != requested)
        return route, alternate_providers(models)


def _can_handle(model: Model, body: dict) -> bool:
    if body.get("tools") and not model.supports_tools:
        return False
    return model.supports_json or not body.get("response_format")


def alternate_providers(models: list[Model]) -> list[Model]:
    """Put the best model of each provider first, so that the second try never goes to the same provider."""
    seen, first, rest = set(), [], []
    for model in models:
        (rest if model.provider.name in seen else first).append(model)
        seen.add(model.provider.name)
    return first + rest
