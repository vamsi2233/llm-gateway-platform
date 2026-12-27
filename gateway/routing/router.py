"""Step 6: decide which models to try, and in which order."""

from gateway.errors import GatewayError
from gateway.providers.base import Usage
from gateway.providers.catalog import Model, ModelCatalog
from gateway.routing.policies import BestQualityPolicy, CheapestPolicy, FastestPolicy
from gateway.routing.stats import ModelStats
from gateway.settings.team_settings import Route


class Router:
    def __init__(self, catalog: ModelCatalog, stats: ModelStats):
        self._catalog = catalog
        self._cheapest = CheapestPolicy(stats)
        self._policies = {
            "cheapest": self._cheapest,
            "fastest": FastestPolicy(stats),
            "best": BestQualityPolicy(),
        }

    def order(self, route: Route, body: dict, first: int | None = None) -> list[Model]:
        """All models that can handle the request, in the order to try them. An A/B test decides which one is 'first'."""
        requested = body.get("model")
        models = [model for model in self._catalog.models if route.allows(model.id) and _can_handle(model, body)]
        if not models:
            raise GatewayError(503, "no_model_available", "no model can handle this request", "server_error")

        # Sort by price first. The second sort keeps that order for models with equal scores.
        models.sort(key=lambda model: self._cheapest.score(model, body))
        models.sort(key=lambda model: self._policies[route.policy].score(model, body))
        models.sort(key=lambda model: model.backup_only)  # last, whatever the policy says
        models.sort(key=lambda model: model.id != first)
        # If the client named a real model, it goes first and the others are its backup.
        models.sort(key=lambda model: model.name != requested)
        return alternate_providers(models)

    def estimate(self, route: Route, body: dict, first: int | None = None) -> tuple[Model, Usage]:
        """The model that would go first, and a guess of the tokens it will use."""
        model = self.order(route, body, first)[0]
        return model, self._cheapest.expected_usage(model, body)

    def names_a_model(self, body: dict) -> bool:
        """True if the client chose a real model itself, and did not leave the choice to us."""
        return any(model.name == body.get("model") for model in self._catalog.models)

    def target(self, route: Route, body: dict, first: int | None = None) -> str:
        """The route, and the model if the client or an A/B test chose it. Used to keep their cached answers apart."""
        return f"{route.id}:{body['model'] if self.names_a_model(body) else first or ''}"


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
