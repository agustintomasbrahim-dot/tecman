import copy
import os
import tempfile
import unittest
from pathlib import Path


_TEST_ROOT = tempfile.TemporaryDirectory()
os.environ["TECMAN_DATA_DIR"] = str(Path(_TEST_ROOT.name) / "data")
os.environ["TECMAN_UPLOADS_DIR"] = str(Path(_TEST_ROOT.name) / "uploads")
os.environ.pop("DATABASE_URL", None)

import app as tecman  # noqa: E402


class MatafuegoRechazadoAdminTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        tecman.app.config.update(TESTING=True, SECRET_KEY="test-only")
        tecman.USE_DB = False
        tecman.TICKETS_FILE = root / "tickets.json"
        self.tickets = [
            self._ticket(1001, "syh_matafuego_rechazado"),
            self._ticket(1002, "syh_asistencia"),
            self._ticket(1003, "syh_asistencia", subcategoria="Otra asistencia"),
            self._ticket(1004, "syh_asistencia", estado="Resuelto"),
        ]
        tecman.save_tickets(self.tickets)
        self.client = tecman.app.test_client()
        self._admin_session()

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _ticket(ticket_id, tipo, subcategoria="Matafuego rechazado", estado="Nuevo"):
        return {
            "id": ticket_id,
            "tipo": tipo,
            "sucursal": "Sucursal 014",
            "descripcion": "Equipo rechazado en control",
            "estado": estado,
            "asignado": "Patricia",
            "prioridad": 2,
            "observaciones": "",
            "creado": "2026-11-17T12:00:00",
            "actualizado": "2026-11-17T12:00:00",
            "categoria": "Seguridad e Higiene",
            "subcategoria": subcategoria,
            "fotos": [],
            "notas": [],
        }

    def _admin_session(self, nombre="Carolina"):
        with self.client.session_transaction() as session:
            session.clear()
            session.update(
                user="admin-test",
                rol="admin",
                nombre=nombre,
                _csrf_token="csrf-test",
            )

    def _resolve(self, ticket_id, csrf="csrf-test"):
        return self.client.post(
            f"/admin/ticket/{ticket_id}",
            data={
                "_csrf_token": csrf,
                "accion": "resolver_matafuego_rechazado",
                "detalle_resolucion": "Equipo reemplazado",
            },
        )

    def test_predicado_reconoce_ambos_tipos_historicos_y_excluye_ajenos_y_finales(self):
        self.assertTrue(tecman._ticket_es_matafuego_rechazado(self.tickets[0]))
        self.assertTrue(tecman._ticket_es_matafuego_rechazado(self.tickets[1]))
        self.assertFalse(tecman._ticket_es_matafuego_rechazado(self.tickets[2]))
        self.assertFalse(tecman._ticket_es_matafuego_rechazado(self.tickets[3]))

    def test_boton_aparece_para_ambas_variantes_abiertas(self):
        for ticket_id in (1001, 1002):
            with self.subTest(ticket_id=ticket_id):
                page = self.client.get(f"/admin/ticket/{ticket_id}").get_data(as_text=True)
                self.assertIn("Marcar como resuelto", page)
                self.assertIn('value="resolver_matafuego_rechazado"', page)

        for ticket_id in (1003, 1004):
            with self.subTest(ticket_id=ticket_id):
                page = self.client.get(f"/admin/ticket/{ticket_id}").get_data(as_text=True)
                self.assertNotIn("Marcar como resuelto", page)

    def test_admin_resuelve_variante_historica_y_conserva_auditoria(self):
        response = self._resolve(1002)
        self.assertEqual(response.status_code, 302)
        saved = next(t for t in tecman.load_tickets() if t["id"] == 1002)
        self.assertEqual(saved["estado"], "Resuelto")
        self.assertEqual(saved["asignado"], "Patricia")
        self.assertIn("Equipo reemplazado", saved["notas"][-1]["texto"])
        self.assertEqual(saved["notas"][-1]["autor"], "Carolina")

    def test_ticket_ajeno_final_csrf_invalido_y_rita_no_mutan(self):
        cases = [(1003, "csrf-test", "Carolina"), (1004, "csrf-test", "Carolina"), (1002, "malo", "Carolina"), (1002, "csrf-test", "Rita")]
        for ticket_id, csrf, nombre in cases:
            with self.subTest(ticket_id=ticket_id, csrf=csrf, nombre=nombre):
                tecman.save_tickets(copy.deepcopy(self.tickets))
                self._admin_session(nombre=nombre)
                before = copy.deepcopy(tecman.load_tickets())
                response = self._resolve(ticket_id, csrf=csrf)
                self.assertIn(response.status_code, (400, 409))
                self.assertEqual(tecman.load_tickets(), before)


if __name__ == "__main__":
    unittest.main()
