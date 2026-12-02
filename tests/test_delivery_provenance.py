import hashlib
import subprocess

from tradutor_pgn import delivery_hashes


def test_provenance_records_commit_dirty_state_and_lock_hash_without_paths(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    lock = tmp_path / "uv.lock"
    lock.write_bytes(b"locked\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "uv.lock"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "test"], check=True)
    info = delivery_hashes.build_provenance(tmp_path, "0.4.0")
    assert len(info["commit"]) in (40, 64)
    assert info["dirty"] is False
    assert info["lock_sha256"] == hashlib.sha256(b"locked\n").hexdigest()
    (tmp_path / "private-name.txt").write_text("secret", encoding="utf-8")
    changed = delivery_hashes.build_provenance(tmp_path, "0.4.0")
    assert changed["dirty"] is True
    assert "private-name" not in str(changed)


def test_provenance_reports_unavailable_git_without_inventing_commit(tmp_path):
    (tmp_path / "uv.lock").write_bytes(b"lock")
    info = delivery_hashes.build_provenance(tmp_path, "0.4.0")
    assert info["commit"] is None
    assert info["dirty"] is None
