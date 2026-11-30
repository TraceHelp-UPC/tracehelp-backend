Feature: Custom CSV ticket exports and executive PDF reports (US23, T108/T110)
  As an IT Leader
  I want to export filtered tickets to CSV and executive KPIs to PDF
  So that I can analyze incidents offline and share executive reports without empty files

  Background:
    Given a workspace with users for every role
    And the workspace settings cache is cleared

  Scenario: IT Leader exports tickets CSV with all 18 columns, SLA/rating fields, and ReportExported audit
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" exports tickets CSV from "2026-11-01" to "2026-11-30"
    Then the response status is 200
    And the tickets CSV attachment has 4 chronological rows with exact schema, SLA, and ratings
    And the export audit log records report "tickets", format "csv" and row_count 4

  Scenario: Tickets CSV supports filters, excludes free-text descriptions, and neutralizes formula injection
    Given the executive metrics sample dataset in the workspace
    And the HIGH priority metrics ticket has formula title "=HYPERLINK(http://x)"
    When the "IT_LEADER" exports filtered tickets CSV from "2026-11-01" to "2026-11-30" with "priority=HIGH"
    Then the response status is 200
    And the filtered tickets CSV has 1 row starting with "'=HYPERLINK" and no description column
    When the "IT_LEADER" exports filtered tickets CSV from "2026-11-01" to "2026-11-30" with "department=ventas"
    Then the response status is 200
    And all exported tickets CSV rows belong to department "Ventas"

  Scenario: IT Leader exports executive metrics PDF directly and as Base64 JSON with ReportExported audit
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" exports metrics PDF from "2026-11-01" to "2026-11-30"
    Then the response status is 200
    And the report response is a valid PDF attachment named "metricas-"
    When the "IT_LEADER" exports metrics PDF as Base64 from "2026-11-01" to "2026-11-30" for department "Finanzas"
    Then the response status is 200
    And the Base64 PDF response decodes to a valid PDF document
    And the workspace has 2 "metrics" ReportExported audit entries

  Scenario: Empty period returns 404 no-data for both tickets.csv and metrics.pdf
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" exports tickets CSV from "2025-01-01" to "2025-01-31"
    Then the response status is 404
    And the problem type is "no-data"
    When the "IT_LEADER" exports metrics PDF from "2025-01-01" to "2025-01-31"
    Then the response status is 404
    And the problem type is "no-data"

  Scenario: Report exports validate filters, date ranges, row limit, and permissions
    Given the executive metrics sample dataset in the workspace
    When the "IT_LEADER" exports filtered tickets CSV from "2026-11-01" to "2026-11-30" with "status=PERDIDO"
    Then the response status is 400
    And the problem type is "invalid-report-filter"
    When the "IT_LEADER" exports tickets CSV from "2026-11-30" to "2026-11-01"
    Then the response status is 400
    And the problem type is "invalid-date-range"
    When the "IT_LEADER" exports tickets CSV from "2026-11-01" to "2026-11-30" with ticket row cap 2
    Then the response status is 400
    And the problem type is "export-too-large"
    When the "ANALYST_L1" exports tickets CSV from "2026-11-01" to "2026-11-30"
    Then the response status is 403
    When the "ANALYST_L1" exports metrics PDF from "2026-11-01" to "2026-11-30"
    Then the response status is 403
    When an unauthenticated client exports metrics PDF
    Then the response status is 401

  Scenario: OpenAPI documents tickets.csv and metrics.pdf export endpoints
    When the client requests the OpenAPI document
    Then the response status is 200
    And the OpenAPI GET "/api/v1/analytics/exports/tickets.csv" documents response "404"
    And the OpenAPI GET "/api/v1/analytics/exports/metrics.pdf" documents response "404"
