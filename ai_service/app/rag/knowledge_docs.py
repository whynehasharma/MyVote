"""Verified MyVote documentation corpus for RAG retrieval.

Every rule and procedure here mirrors the actual implemented MyVote frontend
services and UI workflows without fabricating non-existent features.
"""

from __future__ import annotations

from typing import List

from langchain_core.documents import Document


VERIFIED_MYVOTE_DOCS: List[Document] = [
    Document(
        page_content=(
            "How to Cast a Vote in MyVote:\n"
            "1. Sign in to your MyVote account and navigate to 'Active Elections / Voting' (/vote) from the sidebar.\n"
            "2. Review the elections marked 'Active' and inspect the registered candidates.\n"
            "3. Click the 'Vote' button next to your chosen candidate.\n"
            "4. A confirmation dialog appears summarizing the candidate and election title.\n"
            "5. Click 'Submit Ballot' to record your vote.\n"
            "Important: Votes are final and cannot be changed, retracted, or cast more than once per election."
        ),
        metadata={"source": "voting_procedure", "topic": "voting_process", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "One-Vote-Per-User Rule & Ballot Integrity:\n"
            "MyVote strictly enforces one vote per registered user per election. Once you submit your ballot, "
            "a completion flag (ov:voted:<electionId>:<userId>) is recorded, the 'Vote' button becomes disabled "
            "and displays 'Voted' / 'Ballot Already Submitted', and duplicate ballot attempts are blocked by votingService."
        ),
        metadata={"source": "voting_rules", "topic": "one_vote_rule", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "Voter Eligibility & Disabled Voting Reasons:\n"
            "All registered users with 'Voter' or 'Admin' role whose account status is 'active' are eligible to vote "
            "in any election currently marked 'Active'. The Vote button is disabled if: "
            "(1) you have already voted in that election, or (2) the election is closed/inactive or past its closing deadline."
        ),
        metadata={"source": "eligibility_rules", "topic": "eligibility", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "Account Registration, Login, and Password Management:\n"
            "New users can register on /signup with Full Name, Email, Password (minimum 8 characters), Confirm Password, "
            "and Role (Voter or Admin). Passwords are encrypted using Web Crypto PBKDF2-SHA256 (100,000 iterations, 128-bit per-user salt). "
            "To change your password while signed in, go to 'My Profile / Settings' (/settings), enter your current password, "
            "and set a new password of at least 8 characters. Voters cannot self-modify their registered email in Voter Settings; "
            "if a voter forgets their password, an Administrator must reset it in User Management."
        ),
        metadata={"source": "auth_guide", "topic": "account_security", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "Results & Analytics Visualization:\n"
            "Authenticated users can view live election standings, vote counts, and percentages on the 'Results & Analytics' (/results) page. "
            "Results are displayed with a custom HTML5 2D Canvas horizontal bar chart and color-coded candidate legend, "
            "filterable by All, Active, or Closed elections."
        ),
        metadata={"source": "results_guide", "topic": "results_analytics", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "MyVote Security & Academic Scope:\n"
            "MyVote enforces Role-Based Access Control (RBAC) separating Voter routes (/dashboard, /vote, /results, /settings) "
            "from Administrator routes (/users, /elections, /candidates, /audit). Passwords and hashes are never exposed in tables, "
            "exports, or VoteBot responses. VoteBot is strictly a read-only assistant and cannot cast, modify, or delete ballots."
        ),
        metadata={"source": "security_overview", "topic": "security", "role_scope": "all"},
    ),
    Document(
        page_content=(
            "Administrator Election & Candidate Management Guide:\n"
            "Administrators can create elections on /elections (or press keyboard shortcut 'N' anywhere when not typing in an input) "
            "with a required title and optional closing date/time. Elections with an end timestamp automatically deactivate via a live countdown "
            "when the deadline expires and log an 'election_auto_close' audit event. Administrators can activate/deactivate elections, "
            "add or remove candidates, and reorder ballot display hierarchy (Up/Down) on /elections or /candidates."
        ),
        metadata={"source": "admin_elections", "topic": "admin_election_management", "role_scope": "admin"},
    ),
    Document(
        page_content=(
            "Administrator User Management, CSV Data Portability, and Audit Trail:\n"
            "On /users, administrators can add users (min 8-char password), edit user names/emails/roles without viewing passwords, "
            "set new passwords via 'Change Password', and delete accounts (except their own). "
            "On /settings or the sidebar, administrators can export full system state to CSV (ov-data-YYYY-MM-DD.csv), "
            "import validated CSV backups, or run a Factory Reset. "
            "On /audit, administrators can search and filter the latest 1,000 security audit events (votes, logins, signups, user/election changes)."
        ),
        metadata={"source": "admin_governance", "topic": "admin_users_audit_csv", "role_scope": "admin"},
    ),
]
