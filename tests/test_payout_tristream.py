"""Unit tests for Tri-Stream Payout & Financial Settlement Core (Workout, Club, Meal Plan).

Validates the Stream C Meal Plan agreement:
- Initial Stage (< 100k ETB cumulative): 60% Coach / 40% Dagmawi
- Mature Stage (>= 100k ETB cumulative): 65% Coach / 35% Dagmawi
- Pro-rata operational deduction apportionment across the 3 streams
"""

from __future__ import annotations

from decimal import Decimal
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from api.api import get_pending_payout_stats, confirm_payout, get_payout_history


class TriStreamFinancialCoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_pending_payout_stats_under_100k_milestone(self):
        """Under 100k milestone: Meal plan split is 40% Dagmawi / 60% Coach."""
        db = MagicMock()
        db.fetchval = AsyncMock(return_value=None)
        
        # Pending amounts since checkpoint
        db.fetchrow = AsyncMock()
        db.fetchrow.side_effect = [
            # 1. pending_row: 10,000 products, 6,000 club, 10,000 meal
            {
                "products_total": 10000, "products_count": 10,
                "club_total": 6000, "club_count": 20,
                "meal_total": 10000, "meal_count": 2,
            },
            # 2. club_stats (cumulative): 20,000 ETB (< 50,000 -> initial 60/40)
            {"cumulative_gross": 20000, "total_subscriptions": 65},
            # 3. meal_stats (cumulative): 10,000 ETB (< 100,000 -> initial 40/60)
            {"cumulative_gross": 10000, "total_plans": 2},
            # 4. infra_stats (current_month_burn)
            {"current_month_burn": 1000},
            # 5. unsettled_burn_row: 0 pending deductions
            {"pending_burn": 0},
            # 6. lifetime_stats
            {
                "lt_products_gross": 10000, "lt_club_gross": 20000,
                "lt_meal_gross": 10000, "lt_burn": 1000, "lt_paid": 0,
            }
        ]
        db.fetch = AsyncMock(return_value=[])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_pending_payout_stats(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)
        
        # Gross checks
        self.assertEqual(data["pending_revenue"], 26000.0)
        self.assertEqual(data["products_stream"]["gross"], 10000.0)
        self.assertEqual(data["club_stream"]["gross"], 6000.0)
        self.assertEqual(data["meal_stream"]["gross"], 10000.0)

        # Meal Plan stream under 100k (40% Dag / 60% Coach)
        self.assertEqual(data["meal_stream"]["stage"], "initial_40_60")
        self.assertEqual(data["meal_stream"]["dagmawi_rate"], 0.40)
        self.assertEqual(data["meal_stream"]["coach_rate"], 0.60)
        self.assertEqual(data["meal_stream"]["dagmawi_share"], 4000.0)
        self.assertEqual(data["meal_stream"]["coach_share"], 6000.0)

        # Products (70% Coach / 30% Dag) -> 7,000 Coach / 3,000 Dag
        self.assertEqual(data["products_stream"]["coach_share"], 7000.0)
        self.assertEqual(data["products_stream"]["dagmawi_share"], 3000.0)

        # Club under 50k (60% Coach / 40% Dag) -> 3,600 Coach / 2,400 Dag
        self.assertEqual(data["club_stream"]["coach_share"], 3600.0)
        self.assertEqual(data["club_stream"]["dagmawi_share"], 2400.0)

        # Total payouts
        self.assertEqual(data["coach_total_payout"], 7000.0 + 3600.0 + 6000.0)
        self.assertEqual(data["dagmawi_total_payout"], 3000.0 + 2400.0 + 4000.0)

    async def test_pending_payout_stats_above_100k_milestone(self):
        """Above 100k milestone: Meal plan split transitions to 35% Dagmawi / 65% Coach."""
        db = MagicMock()
        db.fetchval = AsyncMock(return_value=None)
        
        db.fetchrow = AsyncMock()
        db.fetchrow.side_effect = [
            # 1. pending_row: 0 products, 0 club, 20,000 meal
            {
                "products_total": 0, "products_count": 0,
                "club_total": 0, "club_count": 0,
                "meal_total": 20000, "meal_count": 4,
            },
            # 2. club_stats
            {"cumulative_gross": 60000, "total_subscriptions": 200},
            # 3. meal_stats: 120,000 ETB (>= 100,000 -> mature 35/65)
            {"cumulative_gross": 120000, "total_plans": 25},
            # 4. infra_stats
            {"current_month_burn": 0},
            # 5. unsettled_burn_row: 0 deductions
            {"pending_burn": 0},
            # 6. lifetime_stats
            {
                "lt_products_gross": 50000, "lt_club_gross": 60000,
                "lt_meal_gross": 120000, "lt_burn": 0, "lt_paid": 0,
            }
        ]
        db.fetch = AsyncMock(return_value=[])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_pending_payout_stats(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)

        # Meal Plan stream above 100k (35% Dag / 65% Coach)
        self.assertEqual(data["meal_stream"]["stage"], "mature_35_65")
        self.assertEqual(data["meal_stream"]["dagmawi_rate"], 0.35)
        self.assertEqual(data["meal_stream"]["coach_rate"], 0.65)
        self.assertEqual(data["meal_stream"]["dagmawi_share"], 7000.0)   # 20,000 * 0.35
        self.assertEqual(data["meal_stream"]["coach_share"], 13000.0)  # 20,000 * 0.65

    async def test_confirm_payout_with_meal_plan(self):
        """Confirming payout correctly logs all 3 streams into payout_history."""
        db = MagicMock()
        db.fetchval = AsyncMock(side_effect=[
            None,  # last_payout_ts
            50000, # club_stats (cumulative)
            80000, # meal_stats (cumulative < 100k)
        ])
        db.fetchrow = AsyncMock(return_value={
            "products_total": 5000,
            "club_total": 3000,
            "meal_total": 4000,
        })

        mock_conn = MagicMock()
        mock_conn.fetchval = AsyncMock(return_value=57)
        mock_conn.execute = AsyncMock()
        mock_conn.transaction = MagicMock()
        mock_conn.transaction.return_value.__aenter__ = AsyncMock()
        mock_conn.transaction.return_value.__aexit__ = AsyncMock()

        db._pool = MagicMock()
        db._pool.acquire = MagicMock()
        db._pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        db._pool.acquire.return_value.__aexit__ = AsyncMock()

        request = MagicMock()
        request.app = {"db": db}
        request.json = AsyncMock(return_value={
            "entry_type": "payout",
            "products_amount": 5000,
            "club_amount": 3000,
            "meal_amount": 4000,
            "deductions": 0,
            "note": "Tri-stream settlement"
        })

        resp = await confirm_payout(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["gross_revenue"], 12000.0)
        self.assertEqual(data["meal_gross"], 4000.0)
        self.assertEqual(data["meal_stage"], "initial_40_60")

        # Coach share: 5000*0.70 (3500) + 3000*0.65 (1950) + 4000*0.60 (2400) = 7850
        self.assertEqual(data["coach_share"], 7850.0)
        # Dagmawi share: 5000*0.30 (1500) + 3000*0.35 (1050) + 4000*0.40 (1600) = 4150
        self.assertEqual(data["dagmawi_share"], 4150.0)

        # Verify settled_by_payout_id linking query ran with the new payout ID (57)
        update_calls = [
            call for call in mock_conn.execute.call_args_list
            if "settled_by_payout_id" in call.args[0]
        ]
        self.assertEqual(len(update_calls), 1)
        self.assertEqual(update_calls[0].args[1], 57)

    async def test_deductions_allocated_solely_to_digital_products(self):
        """All operational deductions are subtracted 100% from digital products, 0% from club & meal plan."""
        db = MagicMock()
        db.fetchval = AsyncMock(return_value=None)
        db.fetchrow = AsyncMock()
        db.fetchrow.side_effect = [
            # 1. pending_row: 10,000 products, 5,000 club, 8,000 meal
            {
                "products_total": 10000, "products_count": 10,
                "club_total": 5000, "club_count": 10,
                "meal_total": 8000, "meal_count": 2,
            },
            # 2. club_stats
            {"cumulative_gross": 20000, "total_subscriptions": 50},
            # 3. meal_stats
            {"cumulative_gross": 10000, "total_plans": 2},
            # 4. infra_stats
            {"current_month_burn": 3000},
            # 5. unsettled_burn_row: 3,000 pending deductions
            {"pending_burn": 3000},
            # 6. lifetime_stats
            {
                "lt_products_gross": 10000, "lt_club_gross": 20000,
                "lt_meal_gross": 10000, "lt_burn": 3000, "lt_paid": 0,
            }
        ]
        db.fetch = AsyncMock(return_value=[])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_pending_payout_stats(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)

        # Assertions on Stream A (Digital Products): Absorbs ALL 3,000 ETB burn
        self.assertEqual(data["products_stream"]["gross"], 10000.0)
        self.assertEqual(data["products_stream"]["deductions"], 3000.0)
        self.assertEqual(data["products_stream"]["net"], 7000.0)
        self.assertEqual(data["products_stream"]["coach_share"], 4900.0)  # 7,000 * 0.70
        self.assertEqual(data["products_stream"]["dagmawi_share"], 2100.0)  # 7,000 * 0.30

        # Assertions on Stream B (Transformation Club): ZERO deductions
        self.assertEqual(data["club_stream"]["gross"], 5000.0)
        self.assertEqual(data["club_stream"]["deductions"], 0.0)
        self.assertEqual(data["club_stream"]["net"], 5000.0)
        self.assertEqual(data["club_stream"]["coach_share"], 3000.0)  # 5,000 * 0.60
        self.assertEqual(data["club_stream"]["dagmawi_share"], 2000.0)  # 5,000 * 0.40

        # Assertions on Stream C (Meal Plan System): ZERO deductions
        self.assertEqual(data["meal_stream"]["gross"], 8000.0)
        self.assertEqual(data["meal_stream"]["deductions"], 0.0)
        self.assertEqual(data["meal_stream"]["net"], 8000.0)
        self.assertEqual(data["meal_stream"]["coach_share"], 4800.0)  # 8,000 * 0.60
        self.assertEqual(data["meal_stream"]["dagmawi_share"], 3200.0)  # 8,000 * 0.40

        # Total Distributable = 7,000 + 5,000 + 8,000 = 20,000 ETB
        self.assertEqual(data["net_distributable"], 20000.0)
        self.assertEqual(data["coach_total_payout"], 4900.0 + 3000.0 + 4800.0)
        self.assertEqual(data["dagmawi_total_payout"], 2100.0 + 2000.0 + 3200.0)

    def test_payout_routes_registration(self):
        """Ensure setup_admin_routes registers the critical payout endpoints."""
        from api.api import setup_admin_routes
        app = web.Application()
        setup_admin_routes(app)
        registered_paths = {route.resource.canonical for route in app.router.routes() if route.resource}
        self.assertIn("/api/admin/payouts/pending", registered_paths)
        self.assertIn("/api/admin/payouts/history", registered_paths)
        self.assertIn("/api/admin/payouts/confirm", registered_paths)

    async def test_settled_expenses_excluded_from_pending_burn(self):
        """Expenses linked via settled_by_payout_id do not reduce Stream A pending revenue."""
        db = MagicMock()
        db.fetchval = AsyncMock(return_value=None)
        db.fetchrow = AsyncMock(side_effect=[
            {
                "products_total": 71677, "products_count": 74,
                "club_total": 3289, "club_count": 11,
                "meal_total": 9500, "meal_count": 2,
            },
            {"cumulative_gross": 26910, "total_subscriptions": 80},
            {"cumulative_gross": 19129.6, "total_plans": 5},
            {"current_month_burn": 0},
            {"pending_burn": 0},
            {
                "lt_products_gross": 413079, "lt_club_gross": 26910,
                "lt_meal_gross": 19129.6, "lt_burn": 128120.69, "lt_paid": 240000,
            },
        ])
        db.fetch = AsyncMock(return_value=[])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_pending_payout_stats(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)
        self.assertEqual(data["pending_deductions"], 0.0)
        self.assertEqual(data["products_stream"]["deductions"], 0.0)
        self.assertEqual(data["products_stream"]["net"], 71677.0)

        # Verify SQL filters settled_by_payout_id IS NULL for pending_burn and expense_only for lt_burn
        sql_calls = [call.args[0] for call in db.fetchrow.call_args_list]
        self.assertTrue(any("settled_by_payout_id IS NULL" in sql for sql in sql_calls))
        self.assertTrue(any("WHERE entry_type = 'expense_only') as lt_burn" in sql for sql in sql_calls))

    async def test_get_payout_history_ordering_and_settled_field(self):
        """History endpoint sorts payout rows first on shared timestamps and returns settled_by_payout_id."""
        db = MagicMock()
        db.fetch = AsyncMock(return_value=[
            {"id": 56, "entry_type": "payout", "settled_by_payout_id": None, "operational_deductions": 18936},
            {"id": 54, "entry_type": "expense_only", "settled_by_payout_id": 56, "operational_deductions": 5186},
        ])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_payout_history(request)
        self.assertEqual(resp.status, 200)

        import json
        rows = json.loads(resp.text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], 56)
        self.assertEqual(rows[1]["settled_by_payout_id"], 56)
        sql = db.fetch.call_args.args[0]
        self.assertIn("CASE WHEN entry_type = 'payout' THEN 0 ELSE 1 END ASC", sql)

    async def test_tax_reserve_per_stream_november_math(self):
        """15% income tax is deducted per stream before splitting and excludes carryover in preview."""
        db = MagicMock()
        # last_payout_ts -> None, carryover -> 4000
        db.fetchval = AsyncMock(side_effect=[None, Decimal("4000.00")])
        db.fetchrow = AsyncMock(side_effect=[
            {
                "products_total": 77665, "products_count": 85,
                "club_total": 3887, "club_count": 13,
                "meal_total": 9500, "meal_count": 2,
            },
            {"cumulative_gross": 27508, "total_subscriptions": 85},
            {"cumulative_gross": 19129.6, "total_plans": 5},
            {"current_month_burn": 21811.31},
            {"pending_burn": 21811.31},
            {
                "lt_products_gross": 423067, "lt_club_gross": 27508,
                "lt_meal_gross": 19129.6, "lt_burn": 149932.0, "lt_paid": 240000,
                "lt_tax_held": 13657.80, "lt_tax_paid": 0,
                "lt_coach_tax_held": 9359.66, "lt_dag_tax_held": 4298.14,
            },
        ])
        db.fetch = AsyncMock(return_value=[])

        request = MagicMock()
        request.app = {"db": db}

        resp = await get_pending_payout_stats(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)
        no_co = data["tax_reserve"]["pending_without_carryover"]
        self.assertEqual(no_co["gross_total"], 91052.0)
        self.assertEqual(no_co["total_tax"], 13657.80)
        self.assertEqual(no_co["net_distributable"], 55582.89)
        self.assertEqual(no_co["coach_total"], 37770.13)
        self.assertEqual(no_co["dagmawi_total"], 17812.76)
        self.assertEqual(data["tax_reserve"]["vault"]["sitting_in_account"], 13657.80)

    async def test_confirm_payout_with_tax_and_tax_payment(self):
        """confirm_payout saves per-stream 15% tax holds and records tax_payment entries."""
        db = MagicMock()
        db.fetchval = AsyncMock(side_effect=[None, 27508, 19129.6])
        db.fetchrow = AsyncMock(return_value={
            "products_total": 77665,
            "club_total": 3887,
            "meal_total": 9500,
        })

        mock_conn = MagicMock()
        mock_conn.fetchval = AsyncMock(side_effect=[59, 60])
        mock_conn.execute = AsyncMock()
        mock_conn.transaction = MagicMock()
        mock_conn.transaction.return_value.__aenter__ = AsyncMock()
        mock_conn.transaction.return_value.__aexit__ = AsyncMock()

        db._pool = MagicMock()
        db._pool.acquire = MagicMock()
        db._pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        db._pool.acquire.return_value.__aexit__ = AsyncMock()

        request = MagicMock()
        request.app = {"db": db}
        request.json = AsyncMock(return_value={
            "entry_type": "payout",
            "products_amount": 77665,
            "club_amount": 3887,
            "meal_amount": 9500,
            "deductions": 21811.31,
            "tax_rate": 0.15,
            "note": "November Payout with 15% Tax Hold",
        })

        resp = await confirm_payout(request)
        self.assertEqual(resp.status, 200)

        import json
        data = json.loads(resp.text)
        self.assertEqual(data["tax_rate"], 0.15)
        self.assertEqual(data["tax_withheld"], 13657.80)
        self.assertEqual(data["coach_share"], 37770.13)
        self.assertEqual(data["dagmawi_share"], 17812.76)

        # Record tax_payment
        tax_req = MagicMock()
        tax_req.app = {"db": db}
        tax_req.json = AsyncMock(return_value={
            "entry_type": "tax_payment",
            "amount": 13657.80,
            "note": "Q4 Digital Income Tax paid to MOR",
        })
        tax_resp = await confirm_payout(tax_req)
        self.assertEqual(tax_resp.status, 200)
        tax_data = json.loads(tax_resp.text)
        self.assertEqual(tax_data["entry_type"], "tax_payment")
        self.assertEqual(tax_data["tax_paid"], 13657.80)


if __name__ == "__main__":
    unittest.main()
