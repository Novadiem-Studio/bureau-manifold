"""Domain exceptions mapped cleanly by REST and MCP surfaces without leaking internals."""

from __future__ import annotations


class BureauError(Exception):
    """Base class for expected domain errors."""

    code: str = "internal"


class NotFoundError(BureauError):
    code = "not_found"


class ConflictError(BureauError):
    code = "conflict"


class InvalidRequestError(BureauError):
    code = "invalid_request"


class UnauthenticatedError(BureauError):
    code = "unauthorized"


class ProbesDisabledError(BureauError):
    code = "probes_disabled"


class WrongPhaseError(ConflictError):
    code = "wrong_phase"


class DuplicateDeliveryError(ConflictError):
    code = "duplicate_delivery"


class SpecIncompleteError(InvalidRequestError):
    code = "spec_incomplete"


class PacketIntegrityError(BureauError):
    code = "packet_integrity"


class GatePairingError(BureauError):
    code = "gate_pairing"


class ConductorOutputError(BureauError):
    """A Conductor reply failed its mode's schema or semantic rules (bounded rework)."""

    code = "conductor_output"


class ProducerOutputError(BureauError):
    """A planning producer reply failed its schema (bounded rework)."""

    code = "producer_output"


class StorageUnavailableError(BureauError):
    code = "storage_unavailable"

    def __init__(self, cause_class: str) -> None:
        super().__init__(cause_class)
        self.cause_class = cause_class
