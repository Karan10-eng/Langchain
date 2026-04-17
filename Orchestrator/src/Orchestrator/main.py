from __future__ import annotations

from fastapi import FastAPI

from Orchestrator.api import build_router
from Orchestrator.debug import trace
from Orchestrator.dependencies import build_registry, get_model
from Orchestrator.orchestrator import build_orchestrator
from Orchestrator.service import OrchestrationService


trace('main.bootstrap.start', {'module': __name__})
model = get_model()
registry = build_registry(model=model)
orchestrator = build_orchestrator(model=model, registry=registry)
service = OrchestrationService(orchestrator=orchestrator)

app = FastAPI(title='Orchestrator')
app.include_router(build_router(service))
trace(
    'main.bootstrap.ready',
    {
        'app_title': app.title,
        'model': model,
        'registered_tools': [contract.name for contract in registry.list_contracts()],
    },
)
