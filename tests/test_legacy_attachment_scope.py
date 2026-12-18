import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


_TEST_ROOT = tempfile.TemporaryDirectory()
os.environ["TECMAN_DATA_DIR"] = str(Path(_TEST_ROOT.name) / "data")
os.environ["TECMAN_UPLOADS_DIR"] = str(Path(_TEST_ROOT.name) / "uploads")
os.environ.pop("DATABASE_URL", None)

import app as tecman  # noqa: E402


class LegacyAttachmentScopeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.uploads = self.root / "uploads"
        self.originals = {
            "PERMISOS_FILE": tecman.PERMISOS_FILE,
            "PERMISOS_DIR": tecman.PERMISOS_DIR,
            "PRESUPUESTOS_DIR": tecman.PRESUPUESTOS_DIR,
            "TICKETS_FILE": tecman.TICKETS_FILE,
            "UPLOADS_DIR": tecman.UPLOADS_DIR,
        }
        tecman.app.config.update(TESTING=True, SECRET_KEY="attachment-scope-test")
        tecman.USE_DB = False
        tecman.UPLOADS_DIR = self.uploads
        tecman.PERMISOS_FILE = self.root / "permisos.json"
        tecman.PERMISOS_DIR = self.uploads / "permisos"
        tecman.PRESUPUESTOS_DIR = self.uploads / "presupuestos"
        tecman.TICKETS_FILE = self.root / "tickets.json"
        tecman.PERMISOS_DIR.mkdir(parents=True)
        tecman.PRESUPUESTOS_DIR.mkdir(parents=True)
        self.client = tecman.app.test_client()

        tecman.save_permisos({"permisos": [
            {
                "id": "perm-own", "sucursal": "Sucursal 014", "sucursal_num": "014",
                "sucursales": [], "archivo": "perm-own.pdf",
            },
            {
                "id": "perm-foreign", "sucursal": "Sucursal 020", "sucursal_num": "020",
                "sucursales": [], "archivo": "perm-foreign.pdf",
            },
        ]})
        for filename in ("perm-own.pdf", "perm-foreign.pdf", "perm-untracked.pdf"):
            (tecman.PERMISOS_DIR / filename).write_bytes(b"%PDF-test")

        tickets = [
            {
                "id": 1, "sucursal": "Sucursal 014", "categoria": "Presupuestos",
                "estado": "Nuevo", "asignado": "Proveedor A",
                "presupuestos": [{"archivo": "budget-own.pdf"}],
            },
            {
                "id": 2, "sucursal": "Sucursal 020", "categoria": "Presupuestos",
                "estado": "Nuevo", "asignado": "Proveedor B",
                "presupuestos": [{"archivo": "budget-foreign.pdf"}],
            },
        ]
        tecman.TICKETS_FILE.write_text(json.dumps(tickets), encoding="utf-8")
        for filename in ("budget-own.pdf", "budget-foreign.pdf", "budget-untracked.pdf"):
            (tecman.PRESUPUESTOS_DIR / filename).write_bytes(b"%PDF-test")

    def tearDown(self):
        tecman.USE_DB = False
        for name, value in self.originals.items():
            setattr(tecman, name, value)
        self.temp.cleanup()

    def _branch_session(self, sucursal):
        with self.client.session_transaction() as session:
            session.clear()
            session["suc_user"] = "scope-test"
            session["suc_nombre"] = sucursal

    def _provider_session(self):
        with self.client.session_transaction() as session:
            session.clear()
            session["prov_user"] = "provider-a"
            session["prov_nombre"] = "Proveedor A"
            session["prov_session_version"] = 1

    def _admin_session(self):
        with self.client.session_transaction() as session:
            session.clear()
            session["user"] = "admin-test"
            session["rol"] = "admin"

    def _get_status(self, path):
        response = self.client.get(path)
        try:
            return response.status_code
        finally:
            response.close()

    def test_permiso_directo_y_static_respetan_sucursal_y_roles(self):
        self._branch_session("Sucursal 014")
        self.assertEqual(self._get_status("/uploads/permisos/perm-own.pdf"), 200)
        self.assertEqual(self._get_status("/static/uploads/permisos/perm-own.pdf"), 200)
        self.assertEqual(self._get_status("/uploads/permisos/perm-foreign.pdf"), 403)
        self.assertEqual(self._get_status("/static/uploads/permisos/perm-foreign.pdf"), 403)
        self.assertEqual(self._get_status("/uploads/permisos/perm-untracked.pdf"), 404)
        self.assertEqual(self._get_status("/static/uploads/permisos/perm-untracked.pdf"), 404)

        self._admin_session()
        self.assertEqual(self._get_status("/uploads/permisos/perm-foreign.pdf"), 200)

        self._provider_session()
        users = {"provider-a": {"nombre": "Proveedor A", "status": "active", "session_version": 1}}
        with patch.object(tecman, "load_proveedor_users", return_value=users):
            self.assertEqual(self._get_status("/uploads/permisos/perm-own.pdf"), 403)
            self.assertEqual(self._get_status("/static/uploads/permisos/perm-own.pdf"), 403)

    def test_presupuesto_legacy_solo_es_visible_para_ticket_autorizado(self):
        self._provider_session()
        users = {"provider-a": {"nombre": "Proveedor A", "status": "active", "session_version": 1}}
        with patch.object(tecman, "load_proveedor_users", return_value=users):
            self.assertEqual(self._get_status("/uploads/presupuestos/budget-own.pdf"), 200)
            self.assertEqual(self._get_status("/static/uploads/presupuestos/budget-own.pdf"), 200)
            self.assertEqual(self._get_status("/uploads/presupuestos/budget-foreign.pdf"), 403)
            self.assertEqual(self._get_status("/static/uploads/presupuestos/budget-foreign.pdf"), 403)
            self.assertEqual(self._get_status("/uploads/presupuestos/budget-untracked.pdf"), 404)
            self.assertEqual(self._get_status("/static/uploads/presupuestos/budget-untracked.pdf"), 404)

        self._branch_session("Sucursal 014")
        self.assertEqual(self._get_status("/static/uploads/presupuestos/budget-own.pdf"), 403)

        self._admin_session()
        self.assertEqual(self._get_status("/uploads/presupuestos/budget-foreign.pdf"), 200)
        self.assertEqual(self._get_status("/static/uploads/presupuestos/budget-foreign.pdf"), 200)


if __name__ == "__main__":
    unittest.main()
