from contextlib import closing
from datetime import date
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import duckdb

from komsu import challenge, insights, policy, stress
from komsu.errors import DataError


class AdvancedResearchTests(unittest.TestCase):
    def test_sealed_challenge_rejects_wrong_seal_wrong_date_and_tampering(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            training = root / "train.duckdb"
            with closing(duckdb.connect(str(training))) as db:
                insights.initialize(db)
                db.execute("""
                    INSERT INTO lead_counts VALUES
                    ('2026-01-01','2026-03-01','District','Private room',1,2,true,10,3),
                    ('2026-04-01','2026-07-01','District','Private room',1,2,true,900,900)
                """)
            baseline, reveal = root / "baseline", root / "reveal"
            for source, flags in ((baseline,("t","t")), (reveal,("f","t"))):
                source.mkdir()
                with gzip.open(source / "calendar.csv.gz","wt") as file:
                    file.write(f"listing_id,date,available\n1,2026-07-15,{flags[0]}\n2,2026-07-15,{flags[1]}\n")
                with gzip.open(source / "listings.csv.gz","wt") as file:
                    file.write("id,neighbourhood_cleansed,room_type,price\n1,District,Private room,100\n2,District,Private room,100\n")
            target = date(2026,7,1)
            bundle = challenge.freeze("Test city", date(2026,4,1), baseline, training, root/"bundles", target)
            seal = (bundle/"seal.txt").read_text().strip()
            manifest = challenge.read_seal(bundle,seal)
            self.assertEqual(manifest["training_records"],10)
            with self.assertRaisesRegex(DataError,"supplied seal"):
                challenge.grade(bundle,reveal,target,"0"*64)
            with self.assertRaisesRegex(DataError,"Reveal date"):
                challenge.grade(bundle,reveal,date(2026,7,2),seal)
            result = challenge.grade(bundle,reveal,target,seal)
            self.assertEqual((result["scored"],result["changed"]),(2,1))
            with self.assertRaisesRegex(DataError,"already"):
                challenge.grade(bundle,reveal,target,seal)
            with (bundle/"predictions.parquet").open("ab") as file:
                file.write(b"tamper")
            with self.assertRaisesRegex(DataError,"fingerprint"):
                challenge.read_seal(bundle,seal)

    def test_stress_minimum_honors_retained_listing_constraint(self):
        hosts = [(1,3,15,15),(2,3,14,14),(3,1,8,8)]
        result = stress.solve(hosts,14,100,38,50,12,draws=20)
        self.assertEqual(result["status"],"Minimum certified")
        self.assertEqual(len(result["removed"]),2)
        self.assertIn(3,[row[0] for row in result["removed"]])
        self.assertLess(result["after_rate"],.24)
        no_feasible = stress.solve(hosts,11,100,38,50,12)
        self.assertFalse(no_feasible["removed"])

    def test_policy_requires_pre_policy_data_and_recovers_known_fixture(self):
        rows = [dict(date=d,counts=[n]*3+[100]*4) for d,n in
                (("2024-06-01",100),("2024-09-01",100),("2025-03-01",80),("2025-06-01",80))]
        self.assertIsNone(policy.estimate(rows[2:],policy.POLICY_DATE,(4,5,6,7)))
        result = policy.estimate(rows,policy.POLICY_DATE,(4,5,6,7))
        self.assertEqual(result["estimate"],-20)
        self.assertEqual(result["pretrend"],0)
