from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class Project:
    platform: str  # "crowdworks" | "lancers" | "coconala"
    id: str
    title: str
    url: str
    summary: str = ""
    category: str = ""
    category_id: Optional[int] = None
    budget: str = ""
    posted_at: Optional[datetime] = None  # launch / publish date
    closes_at: Optional[datetime] = None  # application deadline
    applicants: Optional[int] = None
    client_name: str = ""
    client_id: str = ""
    client_url: str = ""
    client_avatar: str = ""
    client_last_login_minutes: Optional[int] = None
    client_last_login_text: str = ""  # raw text when the site only gives a rough value
    client_is_official: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.id}"
