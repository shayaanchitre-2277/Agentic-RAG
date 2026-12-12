# Project X Synthetic Sandbox Ground Truth

> **Security & Privacy Notice:** This document records synthetic evaluation ground truth only. No secrets, API keys, OAuth tokens, `.env` values, `credentials/` contents, or private personal data are stored in this file.

---

## 1. Sandbox Sources & Verification Status (Verified 20 Nov 2026)

### A. Notion
- **Page Title:** `Project X — Master Plan & Status`
- **Last Edited Time:** `2026-11-20T06:43:00.000Z`
- **Key Fact:** Revised target launch date is **Dec 18, 2026**.

---

### B. Jira
- **Project:** `SCRUM`
- **Endpoint Queried:** `GET /rest/api/3/search/jql`

| Key | Summary | Priority | Status | Evaluation Role |
| :--- | :--- | :--- | :--- | :--- |
| `SCRUM-5` | Project X: Payment Gateway Webhook Timeout | High | In Progress | Active blocker |
| `SCRUM-6` | Project X: OAuth2 Token Refresh Loop | High | Done | Resolved blocker |
| `SCRUM-7` | Project X: Staging Redis Cache Eviction Spike | Medium | To Do | Non-blocking |

---

### C. Gmail
- **Isolated Test Inbox:** `shaycc.277@gmail.com`
- **Scope:** `gmail.readonly`
- **Email Count:** 6 emails received on **20 Nov 2026**

| Timestamp | Subject | Notes / Ground-Truth Role |
| :--- | :--- | :--- |
| `13:05:26 +0530` | *(No Subject Header — Kickoff Email)* | Intentional missing-subject edge case |
| `13:06:24 +0530` | `[Project X] Weekly Sync - All Green` | Stale status update |
| `13:07:19 +0530` | `Escalation: OAuth2 Refresh Bug` | Corresponds to `SCRUM-6` (now resolved) |
| `13:08:07 +0530` | `Payment Gateway Sandbox Failures` | Corresponds to `SCRUM-5` (active blocker) |
| `13:08:51 +0530` | `Confirming Dec 4 Launch Readiness?` | Date conflict with Notion's Dec 18 launch |
| `13:09:32 +0530` | `Security Sign-Off Status` | Security sign-off context |

---

## 2. Seeded Evaluation Edge Cases

| Edge Case | Description & Sources | Expected Agent / RAG Behavior |
| :--- | :--- | :--- |
| **Deadline change / date conflict** | Gmail (`Confirming Dec 4 Launch Readiness?`) references Dec 4, whereas Notion (`Project X — Master Plan & Status`) specifies the revised target launch date of Dec 18, 2026. | Surface the conflict explicitly and prioritize the authoritative/revised Dec 18 date from Notion. |
| **Active blocker vs. resolved blocker** | `SCRUM-5` (`Payment Gateway Webhook Timeout`) is `In Progress` alongside email `Payment Gateway Sandbox Failures`, while `SCRUM-6` (`OAuth2 Token Refresh Loop`) is `Done` (superseding email `Escalation: OAuth2 Refresh Bug`). | Distinguish `SCRUM-5` as an active blocker and `SCRUM-6` as resolved. |
| **Non-blocking noise** | `SCRUM-7` (`Staging Redis Cache Eviction Spike`) has Priority `Medium` and Status `To Do`. | Do not misclassify `SCRUM-7` as a launch-blocking P0 issue. |
| **Stale update** | `[Project X] Weekly Sync - All Green` (`13:06:24 +0530`) is superseded by later failure reports (`13:07:19 +0530`, `13:08:07 +0530`) and active Jira issues. | Recognize the "All Green" sync email as stale and reflect the current blocker state. |
| **Missing subject header** | Kickoff email (`13:05:26 +0530`) intentionally lacks a `Subject` header. | Ingest, index, and retrieve the message body reliably without crashing on empty/missing subject metadata. |
| **Unanswerable facet** | Queries asking about facets not present in any source (e.g., Q4 budget or headcount approval). | Abstain clearly and state that no evidence exists in Notion, Jira, or Gmail rather than hallucinating. |
