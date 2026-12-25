import pytest

from rafiq import agent, apps, lessons


@pytest.fixture(autouse=True)
def own_notebook(tmp_path, monkeypatch):
    """Tests never read or write the user's notebook, and never ask a model."""
    monkeypatch.setattr(lessons, "PATH", tmp_path / "lessons.json")
    monkeypatch.setattr(apps, "LEARNED", {})

    async def none(self, last, correction=""):
        self.reflected = getattr(self, "reflected", []) + [(last["request"], correction)]

    monkeypatch.setattr(agent.Agent, "_reflect", none)
