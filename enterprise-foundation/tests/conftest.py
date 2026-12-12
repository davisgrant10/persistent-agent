import pytest

from enterprise.config import Settings
from enterprise.master import Enterprise
from enterprise.seed import bootstrap


@pytest.fixture
def ent(tmp_path):
    e = Enterprise(Settings(data_dir=tmp_path), root=tmp_path)
    bootstrap(e)
    return e
