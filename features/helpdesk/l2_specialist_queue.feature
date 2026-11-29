Feature: L2 specialist queue, atomic claim, release, and escalated resolution (US25, T82/T84)
  As an L2 Specialist
  I want to browse escalated tickets for my group, claim one exclusively, release it, or resolve it with a visible solution
  So that no two specialists work the same ticket concurrently and collaborators receive their solution

  Background:
    Given a workspace with users for every role
    And specialist L2 users for groups "REDES" and "SEGURIDAD"
    And a second specialist "SPECIALIST_REDES_2" in group "REDES"

  Scenario: Escalated queue shows specialist group and ungrouped tickets ordered by SLA, while L1 sees all
    Given an escalated L2 ticket "Ticket Redes Libre" for group "REDES" claimed by none
    And an escalated L2 ticket "Ticket Redes Tomado" for group "REDES" claimed by "SPECIALIST_REDES_2"
    And an escalated L2 ticket "Ticket Sin Grupo" without group claimed by none
    And an escalated L2 ticket "Ticket Seguridad" for group "SEGURIDAD" claimed by none
    When the "SPECIALIST_REDES" opens the "escalated" queue
    Then the response status is 200
    And the L2 queue contains titles in order "Ticket Redes Libre, Ticket Redes Tomado, Ticket Sin Grupo"
    And the L2 queue does not contain title "Ticket Seguridad"
    When the "ANALYST_L1" opens the "escalated" queue
    Then the response status is 200
    And the L2 queue total is 4

  Scenario: My queue separates L2 claimed escalated tickets from L1 assigned tickets
    Given a ticket reported by the collaborator
    And the ticket is in status "ESCALATED_L2" for group "REDES"
    When the "ANALYST_L1" opens the "mine" queue
    Then the response status is 200
    And the queue is empty
    When the "SPECIALIST_REDES" claims the escalated ticket
    Then the response status is 200
    When the "SPECIALIST_REDES" opens the "mine" queue
    Then the response status is 200
    And the L2 queue total is 1

  Scenario: Claim and release are idempotent and emit audit entries
    Given a ticket reported by the collaborator
    And the ticket is in status "ESCALATED_L2" for group "REDES"
    When the "SPECIALIST_REDES" claims the escalated ticket
    Then the response status is 200
    And the ticket assigned_specialist_id matches "SPECIALIST_REDES"
    When the "SPECIALIST_REDES" claims the escalated ticket
    Then the response status is 200
    And the ticket audit log has 1 "TicketClaimedBySpecialist" event acted by "SPECIALIST_REDES"
    When the "SPECIALIST_REDES" releases the escalated ticket claim
    Then the response status is 200
    And the ticket status is "ESCALATED_L2"
    And the ticket has no assigned specialist
    And the ticket audit log has 1 "TicketClaimReleased" event acted by "SPECIALIST_REDES"

  Scenario: Concurrent or competing claim by a second specialist fails with 409 conflict
    Given a ticket reported by the collaborator
    And the ticket is in status "ESCALATED_L2" for group "REDES" claimed by "SPECIALIST_REDES"
    When the "SPECIALIST_REDES_2" claims the escalated ticket
    Then the response status is 409
    And the error is reported as problem details
    And the problem type is "ticket-claimed-by-another-specialist"
    When the "SPECIALIST_REDES_2" resolves the escalated ticket with solution "Intento paralelo"
    Then the response status is 409
    And the problem type is "ticket-claimed-by-another-specialist"
    When the "SPECIALIST_REDES_2" releases the escalated ticket claim
    Then the response status is 409
    And the problem type is "ticket-claimed-by-another-specialist"

  Scenario: Specialist resolves claimed ticket with visible solution, notification, and audit event
    Given a ticket reported by the collaborator
    And the ticket is in status "ESCALATED_L2" for group "REDES" claimed by "SPECIALIST_REDES"
    When the "SPECIALIST_REDES" resolves the escalated ticket with solution "Se habilito el puerto 1723 en el firewall."
    Then the response status is 200
    And the ticket status is "RESOLVED"
    And the ticket detail for "COLLABORATOR" shows visible solution "Se habilito el puerto 1723 en el firewall."
    And the "COLLABORATOR" receives an "ESCALATED_TICKET_RESOLVED" notification
    And the ticket audit log has 1 "EscalatedTicketResolved" event acted by "SPECIALIST_REDES"

  Scenario: Authorization and state guards enforce group, tickets:resolve_escalated, and tickets:attend_l1
    Given a ticket reported by the collaborator
    And the ticket is in status "ESCALATED_L2" for group "REDES"
    When the "SPECIALIST_SEGURIDAD" claims the escalated ticket
    Then the response status is 403
    And the problem type is "ticket-status-change-forbidden"
    When the "ANALYST_L1" claims the escalated ticket
    Then the response status is 403
    And the problem type is "forbidden"
    When the "ANALYST_L1" resolves the escalated ticket with solution "Intento L1 no autorizado"
    Then the response status is 403
    Given a second ticket in status "PENDING_ASSIGNMENT"
    When the "SPECIALIST_REDES" tries to attend the L1 pending ticket via status PATCH
    Then the response status is 403
    When the "ANALYST_L1" tries to assign the L1 pending ticket to "SPECIALIST_REDES"
    Then the response status is 400

  Scenario: Claiming nonexistent or non-escalated ticket returns 404 or 422
    Given a ticket reported by the collaborator
    And the ticket is in status "ASSIGNED_L1"
    When the "SPECIALIST_REDES" claims the escalated ticket
    Then the response status is 422
    And the problem type is "invalid-ticket-state-transition"
    When the "SPECIALIST_REDES" claims a nonexistent escalated ticket
    Then the response status is 404
    And the problem type is "ticket-not-found"

  Scenario: OpenAPI documents L2 claim and resolve-escalated endpoints
    When the client requests the OpenAPI document
    Then the response status is 200
    And the OpenAPI path "/api/v1/tickets/{ticket_id}/claim" allows methods "post, delete"
    And the OpenAPI operation POST "/api/v1/tickets/{ticket_id}/resolve-escalated" documents response "409"
