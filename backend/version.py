"""Application version & GitHub release metadata.

Keep APP_VERSION in sync with package.json. The release ZIP does not ship
package.json, so the authoritative runtime version lives here.
"""

from __future__ import annotations

APP_VERSION = "1.0.2"
GITHUB_REPO = "Cir-Vampire/mania-skill-calendar"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_RELEASES_URL = f"{GITHUB_REPO_URL}/releases"
GITHUB_LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
