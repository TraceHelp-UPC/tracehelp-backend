Feature: Load-balanced automatic assignment and inactivity release (US16, T72/T73/T75)
  As an IT Support team
  I want pending tickets to be assigned to the least-loaded available L1 analyst and inactive tickets to be released
  So that workload stays balanced and no ticket stalls without attention

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: Pending ticket is assigned automatically to the least-loaded available L1 analyst with tiebreak
    Given L1 analysts "Ana Ocupada" with 2 active tickets, "Bruno Libre" with 0 active tickets, and "Carla Libre" with 0 active tickets
    And an available L2 specialist and an inactive L1 analyst exist in the workspace
    And a self-service proposed ticket "VPN error 809" reported by "COLLABORATOR"
    When the "COLLABORATOR" rejects the self-service recommendation to trigger assignment
    Then the response status is 200
    And the ticket is automatically assigned to analyst "Bruno Libre" in status "ASSIGNED_L1"
    And the ticket status history ends with system assignment containing "0 ticket(s) activo(s)"
    And the ticket audit log records "TicketAssigned" with strategy "LOAD_BALANCED"
    And the "COLLABORATOR" receives a notification whose title ends with "En atención"

  Scenario: Ticket remains PENDING_ASSIGNMENT when no L1 analysts are available or when the rule is disabled
    Given all L1 analysts in the workspace are "UNAVAILABLE"
    And an available L2 specialist and an inactive L1 analyst exist in the workspace
    And a self-service proposed ticket "Impresora sin red" reported by "COLLABORATOR"
    When the "COLLABORATOR" rejects the self-service recommendation to trigger assignment
    Then the response status is 200
    And the ticket remains in status "PENDING_ASSIGNMENT" with no assigned analyst
    Given L1 analyst "Zoe Disponible" becomes "AVAILABLE"
    And automatic assignment is disabled in the workspace
    And a self-service proposed ticket "Outlook congelado" reported by "COLLABORATOR"
    When the "COLLABORATOR" rejects the self-service recommendation to trigger assignment
    Then the response status is 200
    And the ticket remains in status "PENDING_ASSIGNMENT" with no assigned analyst

  Scenario: Manual release reassigns to another available analyst and never back to the releasing analyst
    Given L1 analysts "Ana Uno" with 0 active tickets and "Beto Dos" with 1 active ticket
    And an "ASSIGNED_L1" ticket assigned to "Ana Uno"
    When analyst "Ana Uno" manually releases the ticket to "PENDING_ASSIGNMENT"
    Then the response status is 200
    And the ticket is automatically assigned to analyst "Beto Dos" in status "ASSIGNED_L1"
    Given analyst "Ana Uno" is marked "UNAVAILABLE"
    When analyst "Beto Dos" manually releases the ticket to "PENDING_ASSIGNMENT"
    Then the response status is 200
    And the ticket remains in status "PENDING_ASSIGNMENT" with no assigned analyst

  Scenario: Inactivity release job releases stale ASSIGNED_L1 tickets ignoring collaborator messages and reassigns to another analyst
    Given L1 analysts "Ana Inactiva" with 0 active tickets and "Beto Activo" with 0 active tickets
    And an "ASSIGNED_L1" ticket assigned to "Ana Inactiva" 40 minutes ago with a collaborator message 2 minutes ago
    And an "ASSIGNED_L1" ticket assigned to "Ana Inactiva" 120 minutes ago with an analyst comment 10 minutes ago
    And an "ESCALATED_L2" ticket assigned to "Ana Inactiva" 600 minutes ago
    When the inactivity release job runs
    Then the stale ticket is released and reassigned to "Beto Activo"
    And the ticket audit log records "TicketReleasedForInactivity" for previous analyst "Ana Inactiva"
    And the recently commented ticket and escalated ticket keep their status

  Scenario: Inactivity release respects custom workspace threshold and leaves ticket pending if only idle analyst is available
    Given the workspace inactivity threshold is set to 60 minutes
    And only L1 analyst "Ana Unica" is "AVAILABLE"
    And an "ASSIGNED_L1" ticket "Bajo Umbral" assigned to "Ana Unica" 45 minutes ago
    And an "ASSIGNED_L1" ticket "Sobre Umbral" assigned to "Ana Unica" 65 minutes ago
    When the inactivity release job runs
    Then ticket "Bajo Umbral" remains "ASSIGNED_L1" with "Ana Unica"
    And ticket "Sobre Umbral" remains "PENDING_ASSIGNMENT" with no assigned analyst
