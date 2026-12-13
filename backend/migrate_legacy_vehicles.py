
import argparse
from sqlalchemy import create_engine, text
from config import Config

VEHICLE_GROUPS = [
    ("lorries_12_tyre", "12 Tyre Lorry"),
    ("lorries_14_tyre", "14 Tyre Lorry"),
    ("lorries_16_tyre", "16 Tyre Lorry"),
]


def migrate(dry_run=True):
    engine = create_engine(Config.SQLALCHEMY_DATABASE_URI)

    inserted = 0
    skipped = 0

    try:
        # A transaction ensures all inserts succeed together or roll back.
        with engine.begin() as conn:
            for table, vehicle_type in VEHICLE_GROUPS:
                records = conn.execute(
                    text(f"SELECT vehicle_number, latitude, longitude, last_updated "
                         f"FROM `{table}`")
                ).mappings().all()

                for record in records:
                    registration = (record["vehicle_number"] or "").strip().upper()

                    if not registration:
                        print(f"SKIP: Empty registration in {table}")
                        skipped += 1
                        continue

                    existing = conn.execute(
                        text("""
                            SELECT id FROM vehicle
                            WHERE registration = :registration
                        """),
                        {"registration": registration},
                    ).first()

                    if existing:
                        print(f"SKIP: {registration} already exists")
                        skipped += 1
                        continue

                    values = {
                        "registration": registration,
                        "name": vehicle_type,
                        "vehicle_type": vehicle_type,
                        "capacity_kg": 0,
                        "seating_capacity": 4,
                        "status": "inactive",
                        "fuel_level": 80,
                        "last_lat": record["latitude"],
                        "last_lng": record["longitude"],
                        "last_seen": record["last_updated"],
                    }

                    print(
                        f"{'WOULD IMPORT' if dry_run else 'IMPORTING'}: "
                        f"{registration} | {vehicle_type} | "
                        f"GPS: {record['latitude']}, {record['longitude']} | "
                        f"status=inactive | capacity=0 kg"
                    )

                    if not dry_run:
                        conn.execute(
                            text("""
                                INSERT INTO vehicle
                                (registration, name, vehicle_type, capacity_kg,
                                 seating_capacity, status, fuel_level,
                                 last_lat, last_lng, last_seen)
                                VALUES
                                (:registration, :name, :vehicle_type, :capacity_kg,
                                 :seating_capacity, :status, :fuel_level,
                                 :last_lat, :last_lng, :last_seen)
                            """),
                            values,
                        )

                    inserted += 1

        print("\nMigration summary")
        print("-----------------")
        print(f"{'Would import' if dry_run else 'Imported'}: {inserted}")
        print(f"Skipped: {skipped}")

        if dry_run:
            print("\nDRY RUN ONLY: No database records were changed.")
            print("Review the output before running with --apply.")
        else:
            print("\nMigration committed successfully.")

    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually insert vehicles. Without this flag, only preview.",
    )
    args = parser.parse_args()

    migrate(dry_run=not args.apply)
