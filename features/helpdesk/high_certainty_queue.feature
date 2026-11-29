Feature: High-certainty queue filter, certainty sorting, and serial review (US28, T111/T114)
  As an L1 Analyst
  I want to filter the queue to high-certainty AI answers ready for approval and step through them serially
  So that high-confidence tickets are resolved quickly without interrupting my workflow

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: Ready-to-approve filter shows only pending-review cited answers ordered by certainty
    Given the high-certainty sample queue in the workspace
    When the "ANALYST_L1" queries the certainty queue with "scope=all&ready_to_approve=true&sort=certainty"
    Then the response status is 200
    And the certainty queue returns titles in order "Alta certeza, Media certeza"
    And the first certainty item has certainty_percent 91 and ready_to_approve true

  Scenario: Certainty sort places null certainty last while default SLA sort preserves all tickets
    Given the high-certainty sample queue in the workspace
    When the "ANALYST_L1" queries the certainty queue with "scope=all&sort=certainty"
    Then the response status is 200
    And the certainty queue returns titles in order "Alta certeza, Ya aprobado, Sin cita, Media certeza, Sin evidencia, Sin diagnóstico"
    And certainty item "Sin diagnóstico" has null certainty_percent
    And certainty item "Sin cita" and "Ya aprobado" have ready_to_approve false
    When the "ANALYST_L1" queries the certainty queue with "scope=all"
    Then the response status is 200
    And the certainty queue has 6 items

  Scenario: min_certainty threshold filters tickets by minimum certainty score
    Given the high-certainty sample queue in the workspace
    When the "ANALYST_L1" queries the certainty queue with "scope=all&ready_to_approve=true&min_certainty=0.85"
    Then the response status is 200
    And the certainty queue returns titles in order "Alta certeza"

  Scenario: Serial review endpoint returns next ticket, skips attended ticket, and reports remaining count
    Given the high-certainty sample queue in the workspace
    When the "ANALYST_L1" requests the next ready-to-approve ticket
    Then the response status is 200
    And the next ticket response has title "Alta certeza" and remaining 2
    When the "ANALYST_L1" requests the next ready-to-approve ticket after "Alta certeza"
    Then the response status is 200
    And the next ticket response has title "Media certeza" and remaining 1
    When the "ANALYST_L1" requests the next ready-to-approve ticket with min_certainty 0.99
    Then the response status is 200
    And the next ticket response is empty with remaining 0

  Scenario: High-certainty queue validates query parameters and permissions
    Given the high-certainty sample queue in the workspace
    When the "ANALYST_L1" queries the certainty queue with "min_certainty=1.5"
    Then the response status is 422
    When the "ANALYST_L1" queries the certainty queue with "sort=priority"
    Then the response status is 422
    When the "ANALYST_L1" requests the next ready-to-approve ticket with invalid after "no-uuid"
    Then the response status is 422
    When the "COLLABORATOR" requests the next ready-to-approve ticket
    Then the response status is 403
