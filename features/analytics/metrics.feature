Feature: Consolidated performance metrics and executive dashboard KPIs (TS05, US20, T103/T104/T107)
  As an IT Leader
  I want to consult consolidated KPIs, ROI, breakdowns, daily trend, and department filters
  So that I can evaluate helpdesk performance and self-service impact across periods

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: IT Leader gets consolidated KPIs, ROI, department breakdowns, and 30-day trend
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" requests metrics from "2026-11-01" to "2026-11-30"
    Then the response status is 200
    And the metrics KPIs report total 4, resolved 3, open 1, mttr 5.0, deflection 33.3, fcr 50.0, escalation 25.0, sla 66.7
    And the metrics CSAT reports average 3.5, responses 2, satisfaction_rate 50.0
    And the metrics ROI reports deflected 1, hours_saved 0.3, estimated_savings 20.0 in "USD"
    And the metrics available_departments are "Finanzas, TI, Ventas" and trend has 30 days

  Scenario: Department filter is case-insensitive and isolates indicators for the selected department
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" requests department "finanzas" metrics from "2026-11-01" to "2026-11-30"
    Then the response status is 200
    And the metrics department is "finanzas" with total 2, resolved 2, csat_average 5.0 and deflection 50.0

  Scenario: Period without tickets returns 200 with has_data false and informative message
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" requests metrics from "2025-01-01" to "2025-01-31"
    Then the response status is 200
    And the metrics response reports has_data false with empty-period message and null mttr_hours

  Scenario: Metrics endpoint validates date ranges and date format
    When the "IT_LEADER" requests metrics from "2026-11-30" to "2026-11-01"
    Then the response status is 400
    And the problem type is "invalid-date-range"
    When the "IT_LEADER" requests metrics from "2025-01-01" to "2026-01-02"
    Then the response status is 400
    And the problem type is "invalid-date-range"
    When the "IT_LEADER" requests metrics from "not-a-date" to "2026-11-30"
    Then the response status is 422
    And the problem type is "validation-error"

  Scenario Outline: Roles without analytics:read receive 403 Forbidden on metrics endpoint
    When the "<role>" requests metrics from "2026-11-01" to "2026-11-30"
    Then the response status is 403
    And the problem type is "forbidden"

    Examples:
      | role          |
      | COLLABORATOR  |
      | ANALYST_L1    |
      | SPECIALIST_L2 |

  Scenario: Unauthenticated client receives 401 Unauthorized on metrics endpoint
    When an unauthenticated client requests metrics
    Then the response status is 401
    And the problem type is "unauthorized"
