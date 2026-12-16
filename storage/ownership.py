"""Explicit application ownership mapping. Never infers an owner."""

from __future__ import annotations


def apply_owner_map(connection, mapping: dict) -> dict:
    """Assign user_id only for ids present in mapping.

    Unmapped NULL rows stay NULL. Missing users, conflicting owners, and
    (user, job) collisions are skipped and reported.
    """
    mapped: list[str] = []
    skipped: list[dict] = []
    with connection.cursor() as cursor:
        for application_id, user_id in mapping.items():
            application_key = str(application_id)
            user_key = str(user_id)
            cursor.execute(
                """
                SELECT user_id::text, job_id
                FROM applications
                WHERE id = %s::uuid
                """,
                (application_key,),
            )
            row = cursor.fetchone()
            if row is None:
                skipped.append(
                    {"application_id": application_key, "reason": "missing application"}
                )
                continue
            current_user, job_id = row
            cursor.execute(
                "SELECT 1 FROM users WHERE id = %s::uuid",
                (user_key,),
            )
            if cursor.fetchone() is None:
                skipped.append({"application_id": application_key, "reason": "missing user"})
                continue
            if current_user is not None and current_user != user_key:
                skipped.append(
                    {"application_id": application_key, "reason": "different owner"}
                )
                continue
            cursor.execute(
                """
                SELECT 1
                FROM applications
                WHERE user_id = %s::uuid
                  AND job_id = %s
                  AND id <> %s::uuid
                """,
                (user_key, job_id, application_key),
            )
            if cursor.fetchone() is not None:
                skipped.append(
                    {"application_id": application_key, "reason": "user job collision"}
                )
                continue
            if current_user is None:
                cursor.execute(
                    """
                    UPDATE applications
                    SET user_id = %s::uuid
                    WHERE id = %s::uuid
                    """,
                    (user_key, application_key),
                )
            mapped.append(application_key)

        cursor.execute(
            """
            SELECT id::text
            FROM application_ownership_quarantine
            ORDER BY id::text
            """
        )
        quarantined = [row[0] for row in cursor.fetchall()]

    return {"mapped": mapped, "skipped": skipped, "quarantined": quarantined}
