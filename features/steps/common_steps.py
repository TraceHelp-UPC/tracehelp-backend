"""Steps compartidos por todas las features."""
from behave import given, then


@then("the response status is {status_code:d}")
def step_response_status(context, status_code):
    assert context.response is not None, "No se ejecutó ninguna petición"
    assert context.response.status_code == status_code, (
        f"Se esperaba {status_code} y se obtuvo {context.response.status_code}: {context.response.text}"
    )


@then('the error detail says "{message}"')
def step_error_detail(context, message):
    assert context.response.json()["detail"] == message, context.response.text


@given("automatic assignment is disabled in the workspace")
def step_disable_auto_assignment(context):
    """Escenarios del flujo manual de TS04: sin esto, la asignación automática (US16, T72) tomaría el ticket."""
    from sqlalchemy import text

    from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache

    context.session.execute(
        text(
            "INSERT INTO iam_workspace_settings (workspace_id, auto_assignment_enabled) VALUES (:ws, false) "
            "ON CONFLICT (workspace_id) DO UPDATE SET auto_assignment_enabled = false"
        ),
        {"ws": context.workspace.id},
    )
    context.session.flush()
    get_workspace_settings_cache().invalidate(context.workspace.id)
