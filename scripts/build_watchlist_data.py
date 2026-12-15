"""Build the synthetic watchlist profiles and placeholder photos used by KYC onboarding screening.

Writes:
  data/watchlist_profiles.csv        one row per list entity: primary name, aliases, addresses, countries
  data/watchlist_photos/*.png        generated placeholder images (not faces of real people)

Every entity is fictional. Names come from data/sanctions_list.csv so the two lists stay consistent.
Run from the repo root:  python scripts/build_watchlist_data.py
"""

import csv
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PHOTOS = DATA / "watchlist_photos"

# Synthetic aliases, addresses and countries. Several entities deliberately carry more than one
# identity, to model the "same person, several passports" case in the project guide.
PROFILES: dict[str, dict[str, list[str]]] = {
    "Volkov Meridian Holdings": {
        "aliases": ["V. Meridian Holdings Ltd", "Volkov Meridian Hldgs"],
        "addresses": ["14 Harbour Quay, Testport"],
        "countries": ["XX"],
    },
    "Desmond Argent Trading Co": {
        "aliases": ["D. Argent Trading"],
        "addresses": ["7 Mill Row, Sampleford"],
        "countries": ["YY"],
    },
    "Riverline Shadow Logistics": {
        "aliases": ["Riverline Logistics Shadow"],
        "addresses": ["102 Dock Lane, Fictionville"],
        "countries": ["ZZ"],
    },
    "Caspian Vale Ventures": {
        "aliases": ["Caspian Vale Ventures LLP"],
        "addresses": ["3 Lantern Court, Testport"],
        "countries": ["XX"],
    },
    "Orlov Fenwick Partners": {
        "aliases": ["O. Fenwick Partners"],
        "addresses": ["55 Cedar Way, Sampleford"],
        "countries": ["YY"],
    },
    "Ilse Marrow Kantor": {
        "aliases": ["Ilse M. Kantor", "Ilse Marrow-Kantor"],
        "addresses": ["9 Pine Crescent, Fictionville", "21 Quarry Road, Testport"],
        "countries": ["ZZ", "XX"],  # two passports, two countries
    },
    "Tomas Brindle Okafor": {
        "aliases": ["T. Brindle Okafor"],
        "addresses": ["40 Willow Terrace, Sampleford"],
        "countries": ["XX"],
    },
    "Sanaa Quill Dorsetti": {
        "aliases": ["Sanaa Q. Dorsetti", "S. Quill"],
        "addresses": ["8 Bramble Lane, Testport"],
        "countries": ["YY"],
    },
    "Halden Forge Imports": {
        "aliases": ["Halden Forge Import Co"],
        "addresses": ["66 Anvil Street, Fictionville"],
        "countries": ["ZZ"],
    },
    "Mirela Stroud Vance": {
        "aliases": ["Mirela S. Vance", "M. Stroud-Vance"],
        "addresses": ["12 Juniper Close, Sampleford", "5 Kiln Yard, Testport"],
        "countries": ["XX", "YY"],
    },    "Teodor Ashgrave Mell": {
        "aliases": ["T. Ashgrave", "Teo Mell"],
        "addresses": ["17 Ferrier Walk, Vexmoor"],
        "countries": ["ZZ"],
    },
    "Ruvena Calder Thane": {
        "aliases": ["R. Calder-Thane"],
        "addresses": ["2 Sable Rise, Nullbrook"],
        "countries": ["ZZ"],
    },
    "Oskar Brenmoor Field": {
        "aliases": ["O. Brenmoor", "Oskar B. Field"],
        "addresses": ["88 Thistle Mews, Vexmoor", "4 Coldharbour Road, Testport"],
        "countries": ["XX", "ZZ"],
    },
    "Dalia Ferrane Sohn": {
        "aliases": ["D. Ferrane"],
        "addresses": ["31 Larkfield Court, Nullbrook"],
        "countries": ["YY"],
    },
    "Corvin Hask Almeida": {
        "aliases": ["C. Hask", "Corvin Almeida-Hask"],
        "addresses": ["5 Gantry Lane, Fictionville"],
        "countries": ["ZZ"],
    },
    "Lune Westerholt Imports": {
        "aliases": ["Lune Westerholt Import Co"],
        "addresses": ["210 Quayside Row, Nullbrook"],
        "countries": ["ZZ"],
    },
    "Mavra Telkin Foundation": {
        "aliases": ["Telkin Charitable Fund"],
        "addresses": ["12 Mercy Street, Vexmoor"],
        "countries": ["XX"],
    },
    "Ysolde Harrow Penn": {
        "aliases": ["Y. Harrow-Penn"],
        "addresses": ["44 Briarwood Gate, Testport"],
        "countries": ["YY"],
    },
    "Benedek Corrow Lisk": {
        "aliases": ["B. Corrow", "Ben C. Lisk"],
        "addresses": ["19 Foundry Steps, Fictionville"],
        "countries": ["XX"],
    },
    "Halcyon Mirrow Dyer": {
        "aliases": ["H. Mirrow Dyer"],
        "addresses": ["7 Cinder Court, Sampleford"],
        "countries": ["ZZ"],
    },
    "Anselm Corradine Tovey": {
        "aliases": ["A. Corradine", "Anselm C. Tovey"],
        "addresses": ["26 Greyfriar Lane, Nullbrook"],
        "countries": ["ZZ"],
    },
    "Marisol Quenby Adair": {
        "aliases": ["M. Quenby"],
        "addresses": ["21 Spindle Row, Vexmoor", "9 Alder Gardens, Testport"],
        "countries": ["XX", "YY"],
    },
    "Garrick Felnor Osei-Lund": {
        "aliases": ["G. Felnor", "Garrick F. Lund"],
        "addresses": ["55 Harrowgate Parade, Fictionville"],
        "countries": ["ZZ"],
    },
    "Solvane Tarrick Holdings": {
        "aliases": ["Solvane Trading Partners"],
        "addresses": ["808 Marlow Industrial Estate, Nullbrook"],
        "countries": ["YY"],
    },
    "Priya Velzane Okonkwo-Hale": {
        "aliases": ["P. Velzane"],
        "addresses": ["3 Hollin Terrace, Testport"],
        "countries": ["XX"],
    },
    "Ferdinand Oakhurst Maddox": {
        "aliases": ["F. Oakhurst"],
        "addresses": ["14 Bellweather Drive, Sampleford"],
        "countries": ["YY"],
    },
    "Lysander Quade Imports": {
        "aliases": ["Quade Import Syndicate"],
        "addresses": ["72 Tanner's Wharf, Fictionville"],
        "countries": ["ZZ"],
    },
    "Nadezhda Corvelle Strand": {
        "aliases": ["N. Corvelle", "Nadia Strand"],
        "addresses": ["90 Ashcombe Rise, Vexmoor"],
        "countries": ["YY", "ZZ"],
    },
    "Ostrava Blythe Cooperative": {
        "aliases": ["Blythe Cooperative Ltd"],
        "addresses": ["11 Millrace Yard, Nullbrook"],
        "countries": ["XX"],
    },
    "Emrys Thorncroft Vole": {
        "aliases": ["E. Thorncroft", "Emrys T. Vole"],
        "addresses": ["27 Kestrel Hill, Sampleford", "5 Orchard Close, Testport"],
        "countries": ["XX", "ZZ"],
    },
}

PROFILE_FIELDS = ["entity_id", "primary_name", "aliases", "addresses", "countries", "entity_type", "status", "photo_file"]


def read_sanctions() -> list[dict[str, str]]:
    with (DATA / "sanctions_list.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def placeholder_photo(entity_id: str, path: Path) -> None:
    """A labelled colour tile. Not a face; it only lets the image path be exercised offline."""
    seed = sum(ord(c) for c in entity_id)
    colour = ((seed * 37) % 200 + 30, (seed * 91) % 200 + 30, (seed * 53) % 200 + 30)
    img = Image.new("RGB", (256, 256), colour)
    ImageDraw.Draw(img).text((16, 120), entity_id, fill=(0, 0, 0))
    img.save(path, format="PNG")


def build() -> int:
    PHOTOS.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, entry in enumerate(read_sanctions(), start=1):
        name = entry["entity_name"]
        profile = PROFILES[name]  # every list entity must have a profile
        entity_id = f"WL-{index:03d}"
        photo_file = f"{entity_id}.png"
        placeholder_photo(entity_id, PHOTOS / photo_file)
        rows.append(
            {
                "entity_id": entity_id,
                "primary_name": name,
                "aliases": "|".join(profile["aliases"]),
                "addresses": "|".join(profile["addresses"]),
                "countries": "|".join(profile["countries"]),
                "entity_type": entry["entity_type"],
                "status": entry["status"],
                "photo_file": f"watchlist_photos/{photo_file}",
            }
        )
    with (DATA / "watchlist_profiles.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=PROFILE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


if __name__ == "__main__":
    print(f"wrote {build()} watchlist profiles to data/watchlist_profiles.csv")
