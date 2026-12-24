import unittest

from scripts import window_vfs_cache as vfs


class WindowVfsCacheTest(unittest.TestCase):
    def test_activate_appends_ld_preload_and_flag(self):
        raw = b"stratosWindow=1\nmapMergeShim=1\nenvVars=FOO=1 LD_PRELOAD=/data/libmap_merge_shim.so\n"
        out = vfs.activate(raw, "/data/libstratos_vfs_cache.so")
        self.assertIn(b"LD_PRELOAD=/data/libmap_merge_shim.so:/data/libstratos_vfs_cache.so", out)
        self.assertIn(b"STRATOS_VFS_CACHE=1", out)

    def test_activate_creates_ld_preload_when_missing(self):
        raw = b"stratosWindow=1\nmapMergeShim=1\nenvVars=FOO=1\n"
        out = vfs.activate(raw, "/data/libstratos_vfs_cache.so")
        self.assertIn(b"LD_PRELOAD=/data/libstratos_vfs_cache.so", out)
        self.assertIn(b"STRATOS_VFS_CACHE=1", out)

    def test_activate_rejects_conflicts_and_bad_paths(self):
        raw = b"stratosWindow=1\nmapMergeShim=1\nenvVars=STRATOS_VFS_CACHE=0\n"
        with self.assertRaises(ValueError):
            vfs.activate(raw, "/data/libstratos_vfs_cache.so")
        clean = b"stratosWindow=1\nmapMergeShim=1\nenvVars=FOO=1\n"
        with self.assertRaises(ValueError):
            vfs.activate(clean, "relative.so")
        with self.assertRaises(ValueError):
            vfs.activate(clean, "/data/bad path.so")
        with self.assertRaises(ValueError):
            vfs.activate(b"envVars=FOO=1\n", "/data/libstratos_vfs_cache.so")
