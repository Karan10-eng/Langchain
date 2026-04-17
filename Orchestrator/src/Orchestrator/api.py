from __future__ import annotations

from fastapi import APIRouter

from Orchestrator.debug import trace
from Orchestrator.schemas import UserRequest, UserResponse
from Orchestrator.service import OrchestrationService


def build_router(service: OrchestrationService) -> APIRouter:
    trace(
        'api.build_router',
        {
            'service_type': type(service).__name__,
        },
    )
    router = APIRouter()

    @router.get('/health')
    def health() -> dict[str, str]:
        trace('api.health', {'status': 'ok'})
        return {'status': 'ok'}

    @router.post('/chat', response_model=UserResponse)
    async def chat(request: UserRequest) -> UserResponse:
        trace(
            'api.chat.request',
            {
                'message': request.message,
                'user_id': request.user_id,
                'conversation_id': request.conversation_id,
            },
        )
        response = await service.handle_async(request)
        trace(
            'api.chat.response',
            response.model_dump(),
        )
        return response

    return router
