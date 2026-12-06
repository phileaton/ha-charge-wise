"""Apply a charging limit to the OCPP transaction on the selected connector."""

from math import isclose
from typing import TYPE_CHECKING

from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def session_limit_entity(hass: HomeAssistant, target_id: str, switch_id: str) -> str | None:
    """Find the OCPP session number by registry identity, including renamed entities."""
    registry = er.async_get(hass)
    target = registry.async_get(target_id)
    if target is None or target.platform != "ocpp":
        return None
    if target.unique_id.endswith(".session_current_limit"):
        return target_id
    prefix, suffix = "number.ocpp.", ".maximum_current"
    if not (target.unique_id.startswith(prefix) and target.unique_id.endswith(suffix)):
        return None
    station = target.unique_id[len(prefix) : -len(suffix)]
    scope = station
    switch = registry.async_get(switch_id)
    if switch is not None and switch.platform == "ocpp":
        scope = switch.unique_id.removeprefix("switch.ocpp.").removesuffix(".charge_control")
        parent, separator, connector = scope.rpartition(".conn")
        if scope != station and not (separator and parent == station and connector.isdecimal()):
            return None
    entity_id = registry.async_get_entity_id("number", "ocpp", f"{prefix}{scope}.session_current_limit")
    session = registry.async_get(entity_id) if entity_id else None
    if session is None or session.disabled or session.config_entry_id != target.config_entry_id:
        return None
    return session.entity_id


class OcppSessionLimit:
    """Track the command and its charger acknowledgement across transaction changes."""

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        """Bind the confirmation to this session number for its registry lifetime."""
        self.hass = hass
        self.entity_id = entity_id
        self._sent: tuple[tuple[int, str], float] | None = None
        self._pending = False

    def reset(self) -> None:
        """Forget the request when Charge Wise releases the session."""
        self._sent = None
        self._pending = False

    @property
    def transaction_bound(self) -> bool:
        """A connector configured for TxDefaultProfile has no transaction-specific limit."""
        state = self.hass.states.get(self.entity_id)
        return state is None or state.attributes.get("profile_purpose") != "TxDefaultProfile"

    @property
    def transaction(self) -> tuple[int, str] | None:
        """The charger can reuse a transaction ID after rebooting."""
        state = self.hass.states.get(self.entity_id)
        if state is None or state.state == STATE_UNAVAILABLE:
            return None
        transaction = state.attributes.get("transaction_id")
        generation = state.attributes.get("charger_generation")
        if not isinstance(generation, int) or transaction is None or transaction == "":
            return None
        return generation, str(transaction)

    def confirmed(self, amps: float) -> bool:
        """Only the charger's acceptance for the addressed session confirms the amps."""
        transaction = self.transaction
        if transaction is None or self._sent != (transaction, amps):
            return False
        state = self.hass.states.get(self.entity_id)
        accepted = state.attributes.get("confirmed_current") if state else None
        return isinstance(accepted, (int, float)) and isclose(accepted, amps, abs_tol=0.01)

    def retire_pending_request(self) -> bool:
        """Give a replacement transaction its own acknowledgement window."""
        tx = self.transaction
        if self._pending and self._sent and tx is not None and tx != self._sent[0]:
            self.reset()
            return True
        return False

    async def async_apply(self, amps: float) -> bool:
        """Send once per transaction and target while a response is outstanding."""
        transaction = self.transaction
        if transaction is None:
            self.reset()
            return False
        if not self.confirmed(amps) and (not self._pending or self._sent != (transaction, amps)):
            self._sent = (transaction, amps)
            self._pending = True
            try:
                await self.hass.services.async_call(
                    "number", "set_value", {ATTR_ENTITY_ID: self.entity_id, "value": amps}, blocking=True
                )
            except HomeAssistantError, TimeoutError:
                if self.transaction == transaction:
                    self.reset()
                    raise
                return False
        if self.confirmed(amps):
            self._pending = False
            return True
        return False
