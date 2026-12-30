"""Generate the deterministic fictional repository catalog used by the browser.

The original data/packages.json is deliberately not modified. The generated
file contains 10 records for each of the four repository views. Virtual records
are references to packages from all three upstream ecosystems.
"""

from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import random

SEED = 20260415
EVALUATION_DATE = date(2026, 4, 15)
PACKAGES_PER_REPOSITORY = 10
VIRTUAL_PACKAGE_COUNT = 10
OUTPUT = Path(__file__).resolve().parent.parent / "data" / "sample_packages.json"

REPOSITORIES = {
    "remote-npm-central": {
        "type": "npm",
        "prefix": "sample-npm",
        "names": ["atlas-ui", "nexus-utils", "quill-kit", "lumen-components", "vertex-tools", "orbit-http", "pixel-forms", "summit-state"],
        "endpoint": "remote-npm-central",
    },
    "remote-pypi-org": {
        "type": "pypi",
        "prefix": "sample-pypi",
        "names": ["dataforge", "cloudstream", "metricly", "vector-lab", "delta-pipeline", "nova-search", "forge-api", "stream-tools"],
        "endpoint": "remote-pypi-org",
    },
    "remote-maven-central": {
        "type": "maven",
        "prefix": "sample-maven",
        "names": ["com.acme.atlas", "org.aperture.core", "io.northstar", "net.vector", "dev.summit", "com.lumen", "org.quill", "io.orbit"],
        "endpoint": "remote-maven-central",
    },
}

LICENSES = ["Apache-2.0", "MIT", "BSD-3-Clause", "MPL-2.0", "GPL-3.0", "UNLICENSED"]
RELEASE_TYPES = ["stable", "stable", "stable", "beta", "beta", "alpha"]
PUBLISHERS = [
    "trusted-infra-org", "cloud-tools-team", "quick-devs", "open-data-consortium",
    "random-untrusted-dev", "aperture-release-bot", "northstar-maintainers", "community-contributors",
]
VERSIONS = ["1.0.0", "1.1.0", "1.2.0", "2.0.0-beta", "2.1.0"]


def make_record(repository_id: str, index: int, rng: random.Random) -> dict:
    config = REPOSITORIES[repository_id]
    package_type = config["type"]
    base_name = config["names"][index % len(config["names"])]
    name = f"{base_name}-{index + 1:03d}"
    version = rng.choice(VERSIONS)
    # Force a few boundary cases, then use a broad realistic age distribution.
    age_days = [2, 6, 7, 14, 31, 0, 90, 45][index] if index < 8 else rng.randint(0, 120)
    release_date = EVALUATION_DATE - timedelta(days=age_days)
    release_type = rng.choice(RELEASE_TYPES)
    license_name = rng.choices(LICENSES, weights=[30, 25, 15, 10, 10, 10])[0]
    publisher = rng.choice(PUBLISHERS)
    versions = list(dict.fromkeys([version, "1.0.0", "1.1.0", "1.2.0", "2.0.0-beta"]))
    dependencies = [
        {
            "name": f"dependency-{rng.randint(1, 40)}",
            "version": rng.choice(VERSIONS),
            "scope": rng.choice(["runtime", "development", "peer"]),
        }
        for _ in range(rng.randint(0, 4))
    ]
    return {
        "id": f"{config['prefix']}-{index + 1:03d}",
        "name": name,
        "version": version,
        "release_date": release_date.isoformat(),
        "release_type": release_type,
        "license": license_name,
        "publisher": publisher,
        "repository_url": f"https://artifactory.spglobal.local/artifactory/{config['endpoint']}/{name}/{version}",
        "repository_id": repository_id,
        "package_type": package_type,
        "size_bytes": rng.randint(25_000, 75_000_000),
        "dependencies": dependencies,
        "versions": versions,
        "sample": True,
        "source_package_id": None,
        "source_repository_id": None,
    }


def generate() -> list:
    rng = random.Random(SEED)
    records = []
    upstream = []
    for repository_id in REPOSITORIES:
        repository_records = [
            make_record(repository_id, index, rng)
            for index in range(PACKAGES_PER_REPOSITORY)
        ]
        records.extend(repository_records)
        upstream.extend(repository_records)

    # Keep the virtual view small while retaining all three ecosystems. For
    # 10 virtual records this distributes them as 4 npm, 3 PyPI, and 3 Maven.
    package_types = ("npm", "pypi", "maven")
    virtual_counts = {
        package_type: VIRTUAL_PACKAGE_COUNT // len(package_types)
        for package_type in package_types
    }
    virtual_counts["npm"] += VIRTUAL_PACKAGE_COUNT % len(package_types)
    virtual_records = []
    for package_type in package_types:
        candidates = [record for record in upstream if record["package_type"] == package_type]
        selected = rng.sample(candidates, virtual_counts[package_type])
        for index, source in enumerate(selected, start=1):
            virtual = deepcopy(source)
            virtual["id"] = f"sample-virtual-{package_type}-{index:03d}"
            virtual["repository_id"] = "corporate-virtual-repo"
            virtual["source_package_id"] = source["id"]
            virtual["source_repository_id"] = source["repository_id"]
            virtual["repository_url"] = (
                "https://artifactory.spglobal.local/artifactory/corporate-virtual-repo/"
                f"{source['name']}/{source['version']}"
            )
            virtual_records.append(virtual)
    virtual_records.sort(key=lambda record: (record["package_type"], record["name"]))
    records.extend(virtual_records)
    return records


def main() -> None:
    records = generate()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(records)} records to {OUTPUT}")


if __name__ == "__main__":
    main()
