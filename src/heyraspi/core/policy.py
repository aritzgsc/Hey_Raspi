from heyraspi.core.models import Identity


def authorize(identity: Identity, risk: int) -> str:
    if risk not in range(5) or risk == 4:
        return "deny"
    if identity.role not in {"admin", "member", "guest", "voice_local"}:
        return "deny"
    if identity.channel not in {"web", "voice", "telegram_direct", "telegram_group"}:
        return "deny"
    if identity.role == "guest" and risk > 0:
        return "deny"
    if identity.channel == "voice" and risk >= 3:
        return "deny"
    if identity.channel == "telegram_group" and risk >= 2:
        return "deny"
    if risk == 3:
        return "reinforced"
    return "confirm" if risk == 2 else "allow"
