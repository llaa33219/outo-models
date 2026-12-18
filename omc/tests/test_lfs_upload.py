import pytest


class _Recorder:
    """Stand-in progress sink capturing task descriptions for assertions."""

    def __init__(self) -> None:
        self.descriptions: list[str] = []
        self.advances: list[int] = []
        self._next = 0

    def add_task(self, description: str, *, total: float | None = None) -> int:
        self.descriptions.append(description)
        self._next += 1
        return self._next - 1

    def update(self, task_id: int, advance: float = 0, **kwargs: object) -> None:
        self.advances.append(int(advance))

    def remove_task(self, task_id: int) -> None:
        return None


class TestUploadObjectsLabels:
    """Users track file NAMES, not sha prefixes (the field complaint)."""

    def test_tasks_are_named_after_files(self, tmp_path, monkeypatch):
        import httpx

        from outo_models_cli.api.lfs_batch import BatchAction
        from outo_models_cli.api.lfs_upload import upload_objects

        big = tmp_path / "weights-00001-of-00002.safetensors"
        big.write_bytes(b"x" * 4096)
        action = BatchAction(
            oid="a" * 64, size=big.stat().st_size, href="http://srv/put", header={}
        )
        recorder = _Recorder()

        def fake_put(client, **kwargs):
            pass

        monkeypatch.setattr("outo_models_cli.api.lfs_upload._put_stream", fake_put)
        client = httpx.Client()
        try:
            upload_objects(
                client,
                actions=[action],
                paths_by_oid={action.oid: [big]},
                show_progress=False,
                progress=recorder,
            )
        finally:
            client.close()
        assert "weights-00001-of-00002.safetensors" in recorder.descriptions
        assert any(d.startswith("Total (1 object") for d in recorder.descriptions)


class TestPartitionHashingProgress:
    def test_show_progress_true_does_not_crash(self, tmp_path):
        from outo_models_cli.api.lfs import partition_files

        big = tmp_path / "big.bin"
        big.write_bytes(b"y" * 2048)
        small = tmp_path / "small.txt"
        small.write_bytes(b"y")
        partition = partition_files([big, small], cap_bytes=512, show_progress=True)
        assert [f.name for f in partition.small] == ["small.txt"]
        assert partition.large and partition.large[0].path.name == "big.bin"


class Test413SurfacesServerReason:
    def test_put_413_includes_server_detail(self, tmp_path):
        import httpx
        import pytest

        from outo_models_cli.api.lfs_upload import _put_stream
        from outo_models_cli.errors import FileTooLargeError

        big = tmp_path / "shard-00001.safetensors"
        big.write_bytes(b"z" * 32)
        transport = httpx.MockTransport(
            lambda req: httpx.Response(
                413,
                json={
                    "error": (
                        "object exceeds per-object limit 107374182400 bytes "
                        "(raise OUTO_LFS_MAX_OBJECT_BYTES ...)"
                    )
                },
            )
        )
        client = httpx.Client(transport=transport)
        with pytest.raises(FileTooLargeError) as excinfo:
            _put_stream(
                client,
                url="http://srv/put",
                path=big,
                extra_headers={},
                progress=None,
                task_id=None,
            )
        assert "shard-00001.safetensors" in str(excinfo.value)
        assert "OUTO_LFS_MAX_OBJECT_BYTES" in str(excinfo.value)


class TestUploadObjectsConcurrency:
    """Several LFS objects upload at the same time, bounded by `max_workers`."""

    def test_puts_overlap(self, tmp_path, monkeypatch):
        import threading

        import httpx

        from outo_models_cli.api.lfs_batch import BatchAction
        from outo_models_cli.api.lfs_upload import upload_objects

        paths = []
        actions = []
        for i in range(4):
            f = tmp_path / f"shard{i}.bin"
            f.write_bytes(b"x" * 1024)
            paths.append(f)
            actions.append(
                BatchAction(oid=f"{i}" * 64, size=1024, href=f"http://srv/put{i}", header={})
            )

        started = threading.Barrier(4, timeout=5)
        in_flight = threading.Semaphore(0)

        def fake_put(client, **kwargs):
            # Block until all four PUTs are in flight at once.
            in_flight.release()
            started.wait()

        monkeypatch.setattr("outo_models_cli.api.lfs_upload._put_stream", fake_put)
        client = httpx.Client()
        try:
            upload_objects(
                client,
                actions=actions,
                paths_by_oid={a.oid: [p] for a, p in zip(actions, paths, strict=True)},
                show_progress=False,
                progress=_Recorder(),
                max_workers=4,
            )
        finally:
            client.close()

    def test_max_workers_one_stays_serial(self, tmp_path, monkeypatch):
        import httpx

        from outo_models_cli.api.lfs_batch import BatchAction
        from outo_models_cli.api.lfs_upload import upload_objects

        paths = []
        actions = []
        for i in range(3):
            f = tmp_path / f"shard{i}.bin"
            f.write_bytes(b"x" * 512)
            paths.append(f)
            actions.append(
                BatchAction(oid=f"{i}" * 64, size=512, href=f"http://srv/put{i}", header={})
            )

        order: list[str] = []

        def fake_put(client, **kwargs):
            order.append(kwargs["url"])

        monkeypatch.setattr("outo_models_cli.api.lfs_upload._put_stream", fake_put)
        client = httpx.Client()
        try:
            upload_objects(
                client,
                actions=actions,
                paths_by_oid={a.oid: [p] for a, p in zip(actions, paths, strict=True)},
                show_progress=False,
                progress=_Recorder(),
                max_workers=1,
            )
        finally:
            client.close()
        assert order == [a.href for a in actions]

    def test_failure_propagates_and_no_thread_leaks(self, tmp_path, monkeypatch):
        import threading

        import httpx

        from outo_models_cli.api.lfs_batch import BatchAction
        from outo_models_cli.api.lfs_upload import upload_objects
        from outo_models_cli.errors import BadResponseError

        paths = []
        actions = []
        for i in range(4):
            f = tmp_path / f"shard{i}.bin"
            f.write_bytes(b"x" * 256)
            paths.append(f)
            actions.append(
                BatchAction(oid=f"{i}" * 64, size=256, href=f"http://srv/put{i}", header={})
            )

        def fake_put(client, **kwargs):
            if kwargs["url"].endswith("put2"):
                raise BadResponseError("boom")

        monkeypatch.setattr("outo_models_cli.api.lfs_upload._put_stream", fake_put)
        before = {t.name for t in threading.enumerate()}
        client = httpx.Client()
        try:
            with pytest.raises(BadResponseError):
                upload_objects(
                    client,
                    actions=actions,
                    paths_by_oid={a.oid: [p] for a, p in zip(actions, paths, strict=True)},
                    show_progress=False,
                    progress=_Recorder(),
                    max_workers=4,
                )
        finally:
            client.close()
        after = {t.name for t in threading.enumerate()} - before
        assert not any(name.startswith("omc-lfs-put") for name in after)

    def test_missing_source_still_fails_before_any_put(self, tmp_path, monkeypatch):
        import httpx

        from outo_models_cli.api.lfs_batch import BatchAction
        from outo_models_cli.api.lfs_upload import upload_objects
        from outo_models_cli.errors import BadResponseError

        action = BatchAction(oid="a" * 64, size=10, href="http://srv/put", header={})
        calls: list[str] = []

        def fake_put(client, **kwargs):
            calls.append(kwargs["url"])

        monkeypatch.setattr("outo_models_cli.api.lfs_upload._put_stream", fake_put)
        client = httpx.Client()
        try:
            with pytest.raises(BadResponseError):
                upload_objects(
                    client,
                    actions=[action],
                    paths_by_oid={},
                    show_progress=False,
                    progress=_Recorder(),
                    max_workers=4,
                )
        finally:
            client.close()
        assert calls == []
