Feature: Business rules and SLA configuration per workspace (US08, T66/T68)
  As an IT Leader
  I want to configure SLA resolution hours, automatic assignment, inactivity release, and auto-close policies per workspace
  So that ticket queue prioritization and operational rules reflect our organization's policies

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: IT Leader reads default business rules and limits
    When the "IT_LEADER" requests the business rules configuration
    Then the response status is 200
    And the business rules are default with SLA hours CRITICAL 4, HIGH 8, MEDIUM 24, LOW 72
    And the business rules policies are auto_assignment true, inactivity_release 30, auto_close 72
    And the business rules limits include sla_at_risk_ratio 0.75

  Scenario: IT Leader updates business rules, audits ConfigurationChanged once, and keeps RAG untouched
    When the "IT_LEADER" updates business rules with SLA 2, 6, 24, 48, auto_assignment false, inactivity 45, auto_close 48
    Then the response status is 200
    And the business rules response is non-default and updated by "IT_LEADER"
    And the RAG configuration remains default with no updater
    And the business rules audit log has 1 "ConfigurationChanged" entry for section "business_rules"
    When the "IT_LEADER" updates business rules with SLA 2, 6, 24, 48, auto_assignment false, inactivity 45, auto_close 48
    Then the response status is 200
    And the business rules audit log has 1 "ConfigurationChanged" entry for section "business_rules"

  Scenario: Custom SLA rules dynamically change the unassigned queue order and ticket SLA evaluation
    Given a ticket "Bajo antiguo" with priority "LOW" created 70 hours ago in "PENDING_ASSIGNMENT"
    And a ticket "Crítico reciente" with priority "CRITICAL" created 0.5 hours ago in "PENDING_ASSIGNMENT"
    When the "ANALYST_L1" opens the "unassigned" queue
    Then the response status is 200
    And the SLA queue shows titles in order "Bajo antiguo, Crítico reciente" with first SLA status "AT_RISK"
    When the "IT_LEADER" updates business rules with SLA 1, 8, 24, 96, auto_assignment false, inactivity 30, auto_close 72
    Then the response status is 200
    When the "ANALYST_L1" opens the "unassigned" queue
    Then the response status is 200
    And the SLA queue shows titles in order "Crítico reciente, Bajo antiguo" with first SLA hours 1
    And the detail of "Bajo antiguo" for "ANALYST_L1" shows SLA hours 96 and status "ON_TRACK"

  Scenario Outline: Invalid business rules payloads are rejected with 422 validation-error
    When the "IT_LEADER" sends invalid business rules payload '<payload>'
    Then the response status is 422
    And the error is reported as problem details
    And the problem type is "validation-error"
    And the validation errors include field "<field>"

    Examples:
      | payload                                                                                                                        | field                      |
      | {"sla_hours":{"CRITICAL":10,"HIGH":8,"MEDIUM":24,"LOW":72},"auto_assignment_enabled":false,"inactivity_release_minutes":45,"auto_close_resolved_hours":48} | sla_hours                  |
      | {"sla_hours":{"CRITICAL":0,"HIGH":8,"MEDIUM":24,"LOW":72},"auto_assignment_enabled":false,"inactivity_release_minutes":45,"auto_close_resolved_hours":48}  | sla_hours.CRITICAL         |
      | {"sla_hours":{"CRITICAL":2,"HIGH":6,"MEDIUM":24,"LOW":48},"auto_assignment_enabled":false,"inactivity_release_minutes":4,"auto_close_resolved_hours":48}   | inactivity_release_minutes |
      | {"sla_hours":{"CRITICAL":2,"HIGH":6,"MEDIUM":24,"LOW":48},"auto_assignment_enabled":false,"inactivity_release_minutes":45,"auto_close_resolved_hours":721} | auto_close_resolved_hours  |
      | {"sla_hours":{"CRITICAL":2,"HIGH":6,"MEDIUM":24,"LOW":48},"auto_assignment_enabled":"si","inactivity_release_minutes":45,"auto_close_resolved_hours":48}   | auto_assignment_enabled    |
      | {"sla_hours":{"CRITICAL":2,"HIGH":6,"MEDIUM":24,"LOW":48},"auto_assignment_enabled":false,"inactivity_release_minutes":45,"auto_close_resolved_hours":48,"extra":1} | extra |

  Scenario Outline: Roles without required permissions receive 403 Forbidden on business rules endpoints
    When the "<role>" requests the business rules configuration
    Then the response status is 403
    And the problem type is "forbidden"
    When the "<role>" updates business rules with SLA 2, 6, 24, 48, auto_assignment false, inactivity 45, auto_close 48
    Then the response status is 403
    And the problem type is "forbidden"

    Examples:
      | role          |
      | COLLABORATOR  |
      | ANALYST_L1    |
      | SPECIALIST_L2 |

  Scenario: Unauthenticated client receives 401 Unauthorized on business rules endpoints
    When an unauthenticated client requests the business rules configuration
    Then the response status is 401
    And the problem type is "unauthorized"

  Scenario: OpenAPI documents GET and PUT business-rules endpoints
    When the client requests the OpenAPI document
    Then the response status is 200
    And the OpenAPI path "/api/v1/config/business-rules" supports GET and PUT
