"""
Tests for schemas/controls.py

Covers:
  - ControlFrequency: valid values, invalid value
  - ListControlsParams: defaults, all filters, forbidden extra fields,
      page/page_size boundary validation, invalid frequency
  - GetControlParams: valid (empty), extra fields forbidden
  - RequiredEvidence: both valid types, invalid type, optional fields
  - ControlDefinition: valid construction, coerce_none_to_list validator,
      invalid frequency, control_set population
  - Pagination: valid construction
  - ControlListResponse: valid construction, empty controls list
"""
import pytest
from pydantic import ValidationError, TypeAdapter

from schemas.controls import (
    ControlDefinition,
    ControlFrequency,
    ControlListResponse,
    GetControlParams,
    ListControlsParams,
    Pagination,
    RequiredAuditEventEvidence,
    RequiredEvidence,
    RequiredPolicyEvidence,
    RequiredEvidence
)


# ---------------------------------------------------------------------------
# ControlFrequency
# ---------------------------------------------------------------------------


class TestControlFrequency:
    def test_every_build_value_is_valid(self):
        assert ControlFrequency("every_build") == ControlFrequency.every_build

    def test_every_release_value_is_valid(self):
        assert ControlFrequency("every_release") == ControlFrequency.every_release

    def test_quarterly_value_is_valid(self):
        assert ControlFrequency("quarterly") == ControlFrequency.quarterly

    def test_annual_value_is_valid(self):
        assert ControlFrequency("annual") == ControlFrequency.annual

    def test_invalid_value_raises_value_error(self):
        with pytest.raises(ValueError):
            ControlFrequency("daily")

    def test_frequency_is_str_subclass(self):
        assert isinstance(ControlFrequency.quarterly, str)


# ---------------------------------------------------------------------------
# ListControlsParams
# ---------------------------------------------------------------------------


class TestListControlsParams:
    def test_defaults_are_applied_when_no_params_provided(self):
        params = ListControlsParams()
        assert params.control_set is None
        assert params.owner is None
        assert params.frequency is None
        assert params.enabled is True
        assert params.page == 1
        assert params.page_size == 50

    def test_all_filters_accepted_together(self):
        params = ListControlsParams(
            control_set="SOC2",
            owner="security-team",
            frequency=ControlFrequency.quarterly,
            enabled=False,
            page=2,
            page_size=100,
        )
        assert params.control_set == "SOC2"
        assert params.owner == "security-team"
        assert params.frequency == ControlFrequency.quarterly
        assert params.enabled is False
        assert params.page == 2
        assert params.page_size == 100

    def test_frequency_accepts_string_value(self):
        params = ListControlsParams(frequency="annual")
        assert params.frequency == ControlFrequency.annual

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError) as exc_info:
            ListControlsParams(unknown_field="value")
        errors = exc_info.value.errors()
        assert any("extra" in err.get("type", "") for err in errors)

    def test_page_zero_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ListControlsParams(page=0)

    def test_page_negative_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ListControlsParams(page=-1)

    def test_page_size_zero_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ListControlsParams(page_size=0)

    def test_page_size_201_exceeds_maximum_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ListControlsParams(page_size=201)

    def test_page_size_200_is_accepted_at_boundary(self):
        params = ListControlsParams(page_size=200)
        assert params.page_size == 200

    def test_page_size_1_is_accepted_at_boundary(self):
        params = ListControlsParams(page_size=1)
        assert params.page_size == 1

    def test_invalid_frequency_string_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ListControlsParams(frequency="weekly")

    def test_enabled_false_accepted(self):
        params = ListControlsParams(enabled=False)
        assert params.enabled is False


# ---------------------------------------------------------------------------
# GetControlParams
# ---------------------------------------------------------------------------


class TestGetControlParams:
    def test_empty_params_is_valid(self):
        params = GetControlParams()
        assert params is not None

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError) as exc_info:
            GetControlParams(unexpected="value")
        errors = exc_info.value.errors()
        assert any("extra" in err.get("type", "") for err in errors)


# ---------------------------------------------------------------------------
# RequiredEvidence
# ---------------------------------------------------------------------------


class TestRequiredEvidence:
    def test_audit_event_type_is_valid(self):
        ev = RequiredAuditEventEvidence(type="audit_event", pattern="deploy_*", filename="deploy_events.csv")
        assert ev.type == "audit_event"
        assert ev.pattern == "deploy_*"

    def test_policy_type_is_valid(self):
        ev = RequiredPolicyEvidence(type="policy", path="authz/v1/decision", filename="authz_v1_decision.json")
        assert ev.type == "policy"
        assert ev.path == "authz/v1/decision"

    def test_invalid_type_raises_validation_error(self):
        with pytest.raises(ValidationError):
            RequiredAuditEventEvidence(type="log_event", pattern="*", filename="evidence.json")

    def test_optional_fields_default_to_none_except_filename(self):
        ev = RequiredAuditEventEvidence(type="audit_event", pattern="*", filename="audit_events.csv")
        assert ev.filter is None
        assert ev.description is None
        assert ev.filename == "audit_events.csv"

    def test_filter_dict_is_accepted(self):
        ev = RequiredAuditEventEvidence(
            type="audit_event",
            pattern="*",
            filter={"service": "auth-api"},
            filename="auth_events.csv",
        )
        assert ev.filter == {"service": "auth-api"}

    def test_filter_dict_with_null_reason_code_is_accepted(self):
        ev = RequiredAuditEventEvidence(
            type="audit_event",
            pattern="policy.decision.made",
            filter={"reason_code": None},
            filename="policy_decision.csv",
        )
        assert ev.filter == {"reason_code": None}

    def test_filter_dict_with_list_reason_code_is_accepted(self):
        ev = TypeAdapter(RequiredEvidence).validate_python(
            {
                "type": "audit_event",
                "pattern": "policy.decision.made",
                "filter": {"reason_code": ["CODE_A", "CODE_B"]},
                "filename": "policy_decision.csv",
            }
        )
        assert ev.filter == {"reason_code": ["CODE_A", "CODE_B"]}

    def test_filter_dict_with_list_non_reason_code_key_raises_validation_error(self):
        with pytest.raises(ValidationError):
            TypeAdapter(RequiredEvidence).validate_python(
                {
                    "type": "audit_event",
                    "pattern": "*",
                    "filter": {"action": ["READ", "WRITE"]},
                    "filename": "audit_events.csv",
                }
            )

    def test_description_and_filename_are_accepted(self):
        ev = RequiredAuditEventEvidence(
            type="audit_event",
            pattern="security_*",
            description="SAST scan",
            filename="scan_report.json",
        )
        assert ev.description == "SAST scan"
        assert ev.filename == "scan_report.json"

    def test_missing_filename_raises_validation_error(self):
        with pytest.raises(ValidationError):
            RequiredAuditEventEvidence(type="audit_event", pattern="*")

    def test_missing_pattern_raises_validation_error(self):
        with pytest.raises(ValidationError):
            RequiredAuditEventEvidence(type="audit_event", filename="audit_events.csv")

    def test_policy_missing_path_raises_validation_error(self):
        with pytest.raises(ValidationError):
            RequiredPolicyEvidence(type="policy", filename="policy.json")

    def test_policy_missing_filename_raises_validation_error(self):
        with pytest.raises(ValidationError):
            RequiredPolicyEvidence(type="policy", path="authz/v1/decision")

    def test_policy_description_optional(self):
        ev = RequiredPolicyEvidence(type="policy", path="authz/v1/decision", filename="policy.json", description="Test")
        assert ev.description == "Test"


# ---------------------------------------------------------------------------
# ControlDefinition
# ---------------------------------------------------------------------------


class TestControlDefinition:
    def _valid_data(self, **overrides) -> dict:
        data = {
            "control_id": "CTRL-001",
            "title": "Audit Logging",
            "statement": "All actions must be logged",
            "frequency": "quarterly",
            "owner": "security-team",
            "enabled": True,
        }
        data.update(overrides)
        return data

    def test_valid_definition_is_created_with_all_fields(self):
        ctrl = ControlDefinition(**self._valid_data())
        assert ctrl.control_id == "CTRL-001"
        assert ctrl.title == "Audit Logging"
        assert ctrl.statement == "All actions must be logged"
        assert ctrl.frequency == ControlFrequency.quarterly
        assert ctrl.owner == "security-team"
        assert ctrl.enabled is True

    def test_optional_list_fields_default_to_empty_lists(self):
        ctrl = ControlDefinition(**self._valid_data())
        assert ctrl.required_tests == []
        assert ctrl.required_evidence == []

    def test_none_required_tests_coerced_to_empty_list(self):
        ctrl = ControlDefinition(**self._valid_data(required_tests=None))
        assert ctrl.required_tests == []

    def test_none_required_evidence_coerced_to_empty_list(self):
        ctrl = ControlDefinition(**self._valid_data(required_evidence=None))
        assert ctrl.required_evidence == []

    def test_required_tests_list_is_stored_correctly(self):
        ctrl = ControlDefinition(**self._valid_data(required_tests=["test_auth"]))
        assert ctrl.required_tests == ["test_auth"]

    def test_required_evidence_list_is_stored_correctly(self):
        evidence = [{"type": "audit_event", "pattern": "deploy_*", "filename": "deploy_events.csv"}]
        ctrl = ControlDefinition(**self._valid_data(required_evidence=evidence))
        assert len(ctrl.required_evidence) == 1
        assert ctrl.required_evidence[0].type == "audit_event"

    def test_required_evidence_with_null_reason_code_is_accepted(self):
        evidence = [
            {
                "type": "audit_event",
                "pattern": "policy.decision.made",
                "filter": {"reason_code": None},
                "filename": "policy_decision.csv",
            }
        ]
        ctrl = ControlDefinition(**self._valid_data(required_evidence=evidence))
        assert ctrl.required_evidence[0].filter == {"reason_code": None}

    def test_invalid_frequency_raises_validation_error(self):
        with pytest.raises(ValidationError):
            ControlDefinition(**self._valid_data(frequency="weekly"))

    def test_enabled_false_is_accepted(self):
        ctrl = ControlDefinition(**self._valid_data(enabled=False))
        assert ctrl.enabled is False

    def test_missing_required_field_title_raises_validation_error(self):
        data = self._valid_data()
        del data["title"]
        with pytest.raises(ValidationError):
            ControlDefinition(**data)

    def test_missing_required_field_statement_raises_validation_error(self):
        data = self._valid_data()
        del data["statement"]
        with pytest.raises(ValidationError):
            ControlDefinition(**data)


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------


class TestPagination:
    def test_pagination_created_correctly(self):
        pag = Pagination(page=2, page_size=10, total_count=55, total_pages=6)
        assert pag.page == 2
        assert pag.page_size == 10
        assert pag.total_count == 55
        assert pag.total_pages == 6

    def test_zero_total_count_is_valid(self):
        pag = Pagination(page=1, page_size=50, total_count=0, total_pages=0)
        assert pag.total_count == 0
        assert pag.total_pages == 0


# ---------------------------------------------------------------------------
# ControlListResponse
# ---------------------------------------------------------------------------


class TestControlListResponse:
    def test_empty_response_is_valid(self):
        response = ControlListResponse(
            controls=[],
            pagination=Pagination(page=1, page_size=50, total_count=0, total_pages=0),
        )
        assert response.controls == []
        assert response.pagination.total_count == 0

    def test_response_with_controls_is_valid(self):
        ctrl = ControlDefinition(
            control_id="CTRL-001",
            title="T",
            statement="S",
            frequency="quarterly",
            owner="team",
            enabled=True,
        )
        response = ControlListResponse(
            controls=[ctrl],
            pagination=Pagination(page=1, page_size=50, total_count=1, total_pages=1),
        )
        assert len(response.controls) == 1
        assert response.pagination.total_count == 1
