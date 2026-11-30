Feature: Knowledge gap detection and management (US22, T100/T102)
  As an IT Leader
  I want to detect recurring low-confidence topics without manual evidence and track their documentation status
  So that I can prioritize new technical manuals for the knowledge base

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: On-demand analysis groups low-confidence alerts, promotes candidates, and audits detection once
    Given low-confidence alerts for topic "VPN corporativa" in "Red/VPN" with 3 recent tickets and 1 stale ticket
    And 1 low-confidence audit alert for "Outlook no sincroniza" in "Correo"
    When the "IT_LEADER" triggers knowledge gap analysis
    Then the response status is 200
    And the gap analysis summary reports 4 alerts, 2 topics, 1 candidates, 1 new_candidates and similarity_threshold 0.68
    And the workspace has 1 "KnowledgeGapDetected" audit event for topic "red/vpn|vpn corporativa"
    When the "IT_LEADER" lists knowledge gaps
    Then the response status is 200
    And the knowledge gap listing has 2 topics with candidate "Red/VPN · VPN corporativa" and 3 sample tickets
    When the "IT_LEADER" lists knowledge gaps with filters "only_candidates=true"
    Then the response status is 200
    And the knowledge gap listing has 1 topics
    When the "IT_LEADER" triggers knowledge gap analysis
    Then the response status is 200
    And the gap analysis summary reports 0 new_candidates

  Scenario: Documented knowledge gap reopens automatically when a newer alert arrives
    Given low-confidence alerts for topic "VPN corporativa" in "Red/VPN" with 3 recent tickets and 1 stale ticket
    When the "IT_LEADER" triggers knowledge gap analysis
    And the "IT_LEADER" updates the first knowledge gap to status "DOCUMENTED" with note "Manual VPN v3"
    Then the response status is 200
    And the updated knowledge gap has status "DOCUMENTED" and changer "IT_LEADER"
    When a newer low-confidence alert "VPN otra vez" arrives for "VPN corporativa" in "Red/VPN"
    And the "IT_LEADER" triggers knowledge gap analysis
    Then the response status is 200
    When the "IT_LEADER" lists knowledge gaps with filters "status=OPEN"
    Then the response status is 200
    And the first listed knowledge gap has occurrences 4 and note starting with "Reabierto"

  Scenario: Scheduled knowledge_gap_analysis job persists candidates for active workspaces
    Given low-confidence alerts for topic "VPN corporativa" in "Red/VPN" with 3 recent tickets and 1 stale ticket
    When the scheduled knowledge gap analysis job runs
    Then the database holds 1 candidate knowledge gap for the workspace

  Scenario Outline: Roles without required permissions receive 403 Forbidden on knowledge gap endpoints
    When the "<role>" lists knowledge gaps
    Then the response status is 403
    And the problem type is "forbidden"
    When the "<role>" triggers knowledge gap analysis
    Then the response status is 403
    And the problem type is "forbidden"

    Examples:
      | role          |
      | COLLABORATOR  |
      | ANALYST_L1    |
      | SPECIALIST_L2 |

  Scenario: Knowledge gap endpoints validate authentication, status, pagination, and missing gap ID
    When an unauthenticated client lists knowledge gaps
    Then the response status is 401
    When the "IT_LEADER" updates a nonexistent knowledge gap to status "DISMISSED"
    Then the response status is 404
    And the problem type is "knowledge-gap-not-found"
    When the "IT_LEADER" updates a nonexistent knowledge gap to status "CLOSED"
    Then the response status is 422
    And the problem type is "validation-error"
    When the "IT_LEADER" lists knowledge gaps with filters "size=0"
    Then the response status is 400
    And the problem type is "invalid-page-request"
