Feature: Ticket confirmation, 1-5 star rating, reopening, and auto-closure (US18, T88/T90)
  As a collaborator
  I want to confirm resolution with a 1-5 star rating or automatically close unconfirmed tickets
  So that resolved incidents close with feedback and unresolved ones reopen with high priority

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: 5-star rating closes the resolved ticket, exposes latest_rating, and audits without comment text
    Given a resolved ticket with priority "MEDIUM" assigned to "ANALYST_L1" 1 hour ago
    When the "COLLABORATOR" rates the ticket with 5 stars and comment "Mi clave es Secreta123"
    Then the response status is 200
    And the rated ticket has status "CLOSED" and latest_rating 5 in detail with comment "Mi clave es Secreta123"
    And the TicketRated audit entry omits "Secreta123" and records outcome "CLOSED" and has_comment true

  Scenario: 1-2 star rating reopens the ticket with at least HIGH priority and preserves CRITICAL
    Given a resolved ticket with priority "LOW" assigned to "ANALYST_L1" 1 hour ago
    When the "COLLABORATOR" rates the ticket with 2 stars
    Then the response status is 200
    And the rated ticket has status "REOPENED", priority "HIGH" and remains assigned to "ANALYST_L1"
    Given a resolved ticket with priority "CRITICAL" assigned to "ANALYST_L1" 1 hour ago
    When the "COLLABORATOR" rates the ticket with 1 stars
    Then the response status is 200
    And the rated ticket has status "REOPENED", priority "CRITICAL" and remains assigned to "ANALYST_L1"

  Scenario: Reopening a self-service resolved ticket without analyst triggers load-balanced assignment
    Given a resolved ticket with priority "MEDIUM" without analyst 1 hour ago
    When the "COLLABORATOR" rates the ticket with 1 stars
    Then the response status is 200
    And the rated ticket is automatically assigned in DB to "ANALYST_L1" with status "ASSIGNED_L1"

  Scenario: Each resolution cycle stores its own rating record
    Given a resolved ticket with priority "MEDIUM" assigned to "ANALYST_L1" 1 hour ago
    When the "COLLABORATOR" rates the ticket with 1 stars
    Then the response status is 200
    When the ticket is resolved again in DB and rated with 4 stars by "COLLABORATOR"
    Then the response status is 200
    And the ticket has 2 rating records in order "1:REOPENED, 4:CLOSED"

  Scenario: Rating endpoint enforces reporter permissions, visibility, state, and input validation
    Given a resolved ticket with priority "MEDIUM" assigned to "ANALYST_L1" 1 hour ago
    When the "ANALYST_L1" rates the ticket with 5 stars
    Then the response status is 403
    When the "IT_LEADER" rates the ticket with 5 stars
    Then the response status is 404
    When the "COLLABORATOR" rates the ticket with 6 stars
    Then the response status is 422
    When the "COLLABORATOR" rates the ticket with string stars "5"
    Then the response status is 422
    When the "COLLABORATOR" rates the ticket with 4 stars and a 1001-character comment
    Then the response status is 422
    Given a ticket reported by the collaborator
    And the ticket is in status "ASSIGNED_L1"
    When the "COLLABORATOR" rates the status-setup ticket with 4 stars
    Then the response status is 422
    And the problem type is "invalid-ticket-state-transition"

  Scenario: Auto-close job closes only tickets past the workspace threshold and notifies the collaborator
    Given a resolved ticket "Antiguo" with priority "MEDIUM" assigned to "ANALYST_L1" 80 hours ago
    And a resolved ticket "Reciente" with priority "MEDIUM" assigned to "ANALYST_L1" 10 hours ago
    When the auto-close resolved tickets job runs
    Then ticket "Antiguo" is auto-closed with System history, TicketAutoClosed audit, and "Cerrado" notification
    And ticket "Reciente" remains in status "RESOLVED"
    Given the workspace auto-close threshold is set to 6 hours
    When the auto-close resolved tickets job runs
    Then ticket "Reciente" is auto-closed with System history, TicketAutoClosed audit, and "Cerrado" notification
