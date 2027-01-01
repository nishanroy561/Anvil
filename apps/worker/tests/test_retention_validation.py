from datetime import UTC, datetime

import pytest
from anvil_worker.retention import delete_batch


@pytest.mark.parametrize("days", [0, -1])
async def test_delete_batch_rejects_nonpositive_retention_days(days):
    with pytest.raises(ValueError, match="at least 1"):
        await delete_batch(days, datetime.now(UTC), 10)
