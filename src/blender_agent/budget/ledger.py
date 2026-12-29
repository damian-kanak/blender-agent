import sqlite3

from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from contextlib import contextmanager

from blender_agent.budget.pricing import BudgetExceeded


class SpendingLedger:

    SCALE = Decimal("1000000000")

    def __init__(self, database_path):

        self.database_path = Path(database_path)

        self.database_path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with self.transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS transactions (
                    id TEXT PRIMARY KEY,
                    agent TEXT NOT NULL,
                    model TEXT NOT NULL,
                    reserved INTEGER NOT NULL,
                    actual INTEGER,
                    status TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

    @contextmanager
    def transaction(self):

        db = sqlite3.connect(
            self.database_path,
            timeout=10
        )

        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()

        except BaseException:
            db.rollback()
            raise

        finally:
            db.close()

    def encode(self, amount):
        value = Decimal(str(amount)) * self.SCALE

        if not value.is_finite() or value < 0:
            raise ValueError("Invalid monetary amount")

        if value != value.to_integral_value():
            raise ValueError("Amount exceeds ledger precision")

        return int(value)

    def decode(self, amount):
        return Decimal(amount) / self.SCALE

    def reserve(self, agent, model, cost, usable_limit):

        cost = self.encode(cost)
        limit = self.encode(usable_limit)

        with self.transaction() as db:

            committed = db.execute("""
                SELECT COALESCE(SUM(
                    CASE
                        WHEN status = 'reserved'
                            THEN reserved
                        WHEN status = 'settled'
                            THEN actual
                        ELSE 0
                    END
                ), 0)
                FROM transactions
            """).fetchone()[0]

            if committed + cost > limit:
                raise BudgetExceeded(
                    "Persistent budget exceeded"
                )

            request_id = str(uuid4())

            db.execute("""
                INSERT INTO transactions
                (id, agent, model, reserved, status)
                VALUES (?, ?, ?, ?, 'reserved')
            """, (
                request_id,
                agent,
                model,
                cost
            ))

        return request_id

    def settle(self, request_id, actual_cost):

        with self.transaction() as db:

            result = db.execute("""
                UPDATE transactions
                SET actual = ?, status = 'settled'
                WHERE id = ? AND status = 'reserved'
            """, (
                self.encode(actual_cost),
                request_id
            ))

            if result.rowcount != 1:
                raise ValueError(
                    "Invalid or already settled reservation"
                )

    def totals(self):

        with self.transaction() as db:

            spent, reserved = db.execute("""
                SELECT
                    COALESCE(SUM(
                        CASE WHEN status = 'settled'
                        THEN actual ELSE 0 END
                    ), 0),
                    COALESCE(SUM(
                        CASE WHEN status = 'reserved'
                        THEN reserved ELSE 0 END
                    ), 0)
                FROM transactions
            """).fetchone()

        return {
            "spent": self.decode(spent),
            "reserved": self.decode(reserved)
        }