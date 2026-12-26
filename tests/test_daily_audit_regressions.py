import csv
import datetime
import io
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


class DailyAuditRegressionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        tecman.app.config.update(TESTING=True, SECRET_KEY="daily-audit-test")
        tecman.USE_DB = False
        self.client = tecman.app.test_client()

    def tearDown(self):
        tecman.USE_DB = False
        self.temp.cleanup()

    def test_admin_login_syh_conserva_rol_y_abre_el_panel(self):
        admins = {
            "auditor": {
                "password": "test-password",
                "nombre": "Auditor",
                "rol": "admin",
            }
        }
        with patch.object(tecman, "ADMINS", admins), \
             patch.object(tecman, "SYH_USERS", {}), \
             patch.object(tecman, "load_syh", return_value={}):
            with self.client.session_transaction() as session:
                session["_csrf_token"] = "csrf-test"
            response = self.client.post(
                "/syh/login",
                data={
                    "_csrf_token": "csrf-test",
                    "usuario": "auditor",
                    "password": "test-password",
                },
            )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/syh")
            with self.client.session_transaction() as session:
                self.assertEqual(session["rol"], "admin")
                self.assertEqual(session["syh_user"], "auditor")
            panel = self.client.get("/syh")

        self.assertEqual(panel.status_code, 200)

    def test_login_syh_directo_limpia_una_sesion_de_otro_portal(self):
        with self.client.session_transaction() as session:
            session["user"] = "usuario-anterior"
            session["rol"] = "compras"
            session["_csrf_token"] = "csrf-test"
        syh_users = {"patricia": {"password": "test-password", "nombre": "Patricia"}}
        with patch.object(tecman, "SYH_USERS", syh_users), \
             patch.object(tecman, "load_syh", return_value={}):
            response = self.client.post(
                "/syh/login",
                data={
                    "_csrf_token": "csrf-test",
                    "usuario": "patricia",
                    "password": "test-password",
                },
            )
            self.assertEqual(response.status_code, 302)
            panel = self.client.get("/syh")

        self.assertEqual(panel.status_code, 200)
        with self.client.session_transaction() as session:
            self.assertNotIn("user", session)
            self.assertNotIn("rol", session)
            self.assertEqual(session["syh_user"], "patricia")

    def test_exportar_tolera_campos_legacy_ausentes(self):
        tickets = [{
            "id": 1,
            "sucursal": "Sucursal 001",
            "categoria": "Electricidad",
            "subcategoria": "Iluminación",
            "descripcion": "Prueba",
            "prioridad": 2,
            "estado": "Nuevo",
            "asignado": "Mantenimiento",
            "fecha": "2026-11-12T10:00:00",
        }]
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_tickets", return_value=tickets):
            response = self.client.get("/admin/exportar")

        self.assertEqual(response.status_code, 200)
        rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows[1][0], "1")
        self.assertEqual(rows[1][8], "")
        self.assertEqual(rows[1][9], "2026-11-12")
        self.assertEqual(rows[1][10], "")

    def test_resumen_funciona_en_json_y_usa_fecha_creado(self):
        today = datetime.date.today().isoformat()
        dispatch_file = Path(self.temp.name) / "alertas_syh_dispatch.json"
        tickets = [
            {
                "id": 1,
                "sucursal": "Sucursal 001",
                "categoria": "Electricidad",
                "subcategoria": "Iluminación",
                "descripcion": "Prueba",
                "prioridad": 2,
                "estado": "Nuevo",
                "creado": f"{today}T04:00:00",
            },
            {
                "id": 2,
                "sucursal": "Sucursal 002",
                "categoria": "Plomería",
                "subcategoria": "Pérdida",
                "descripcion": "Prueba",
                "prioridad": 3,
                "estado": "Resuelto",
                "fecha_cierre": f"{today}T03:30:00",
                "creado": "2026-01-01T08:00:00",
            },
        ]
        alertas = {
            "alertas": [
                {
                    "id": "matafuego:001",
                    "sucursal_num": "001",
                    "estado": "Vencidos",
                    "tipos": "ABC",
                }
            ]
        }

        with patch.dict(os.environ, {"BACKUP_SECRET": "unit-secret"}), \
             patch.object(tecman, "ALERTAS_SYH_DISPATCH_FILE", dispatch_file), \
             patch.object(tecman, "load_tickets", return_value=tickets), \
             patch.object(tecman, "load_alertas_syh", return_value=alertas), \
             patch.object(tecman, "_telegram_notify") as telegram_notify, \
             patch.object(tecman, "_db_cfg_get", side_effect=AssertionError("JSON no debe consultar ConfigDB")):
            response = self.client.get("/api/resumen?token=unit-secret")
            second = self.client.get("/api/resumen?token=unit-secret")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(second.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["resueltos_hoy"], 1)
        self.assertEqual(len(payload["nuevos_ultimas_24h"]), 1)
        self.assertEqual(payload["nuevos_ultimas_24h"][0]["fecha"], today)
        telegram_notify.assert_called_once()
        dispatch = json.loads(dispatch_file.read_text(encoding="utf-8"))
        self.assertEqual(dispatch["telegram_notif_fecha"], today)

    def test_confirmar_recepcion_rechaza_post_sin_csrf_antes_de_mutar(self):
        with self.client.session_transaction() as session:
            session.update(suc_user="sucursal-test", suc_nombre="Sucursal 001")
        with patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "load_tickets") as load_tickets:
            response = self.client.post("/confirmar-recepcion/1")

        self.assertEqual(response.status_code, 400)
        load_tickets.assert_not_called()

    def test_oficina_rechaza_login_sin_csrf(self):
        with patch.object(tecman, "OFICINA_LOCAL_USERS", {
            "auditoria": {
                "password": "test-password",
                "nombre": "Auditoría",
                "sector": "Sistemas",
                "sede": "Central - Dabra",
            }
        }):
            response = self.client.post(
                "/oficina/login",
                data={"usuario": "auditoria", "password": "test-password"},
            )

        self.assertEqual(response.status_code, 400)
        with self.client.session_transaction() as session:
            self.assertNotIn("oficina_user", session)

    def test_login_local_sucursal_y_selector_oficina_rechazan_post_sin_csrf(self):
        with patch.object(tecman, "SUCURSAL_LOCAL_LOGIN_ENABLED", True), \
             patch.object(tecman, "SUCURSAL_USERS", {
                 "suc001": {"password": "test-password", "sucursal": "Sucursal 001"},
             }):
            login = self.client.post(
                "/sucursal/login",
                data={"usuario": "suc001", "password": "test-password"},
            )
        self.assertEqual(login.status_code, 400)
        with self.client.session_transaction() as session:
            self.assertNotIn("suc_user", session)
            session.update(
                suc_user="oficina-test",
                suc_nombre="Central - Dabra",
                oficina_user="oficina-test",
                oficina_sector="Todos",
            )
        with patch.object(tecman, "_session_auth_is_valid", return_value=True):
            seleccion = self.client.post("/oficina/seleccionar", data={"sede": "garin"})
        self.assertEqual(seleccion.status_code, 400)
        with self.client.session_transaction() as session:
            self.assertEqual(session["suc_nombre"], "Central - Dabra")

    def test_permisos_rechazan_post_sin_csrf_antes_de_leer_o_mutar(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_permisos") as load_permisos:
            admin_response = self.client.post("/admin/permisos")
        self.assertEqual(admin_response.status_code, 400)
        load_permisos.assert_not_called()

        with self.client.session_transaction() as session:
            session.clear()
            session.update(suc_user="sucursal-test", suc_nombre="Sucursal 001")
        with patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "load_permisos") as load_permisos:
            suc_response = self.client.post("/suc/permisos/permiso-1/fao")
        self.assertEqual(suc_response.status_code, 400)
        load_permisos.assert_not_called()

    def test_alias_estatico_no_salta_autorizacion_de_habilitaciones(self):
        habilitaciones_dir = tecman.UPLOADS_DIR / "habilitaciones"
        habilitaciones_dir.mkdir(parents=True, exist_ok=True)
        archivo = habilitaciones_dir / "auditoria.pdf"
        archivo.write_bytes(b"%PDF-1.4\n")
        self.addCleanup(archivo.unlink, missing_ok=True)

        with self.client.session_transaction() as session:
            session.update(suc_user="sucursal-test", suc_nombre="Sucursal 002")
        with patch.object(tecman, "_session_auth_is_valid", return_value=True):
            response = self.client.get("/static/uploads/habilitaciones/auditoria.pdf")

        self.assertEqual(response.status_code, 404)

    def test_formularios_de_permisos_y_oficinas_incluyen_csrf(self):
        templates = (
            "admin_permisos.html",
            "suc_panel.html",
            "oficina_login.html",
            "suc_login.html",
            "oficina_seleccionar.html",
        )
        for template in templates:
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertIn('name="_csrf_token" value="{{ csrf_token() }}"', source, template)

    def test_borrados_syh_requieren_csrf_antes_de_leer_o_mutar(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_syh") as load_syh:
            borrar = self.client.post("/admin/syh/borrar-doc", data={"suc_num": "222", "contiene": "informe"})
            limpiar = self.client.post("/admin/syh/limpiar-222")

        self.assertEqual(borrar.status_code, 400)
        self.assertEqual(limpiar.status_code, 400)
        load_syh.assert_not_called()

    def test_formularios_de_borrado_syh_incluyen_csrf(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin", _csrf_token="csrf-test")
        syh = {
            "222": {
                "documentos_detallados": [{"nombre": "Informe", "archivo": "informe.pdf"}],
            }
        }
        with patch.object(tecman, "load_syh", return_value=syh):
            response = self.client.get("/admin/syh/docs?suc=222")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True).count('name="_csrf_token" value="csrf-test"'), 2)

    def test_acciones_admin_destructivas_o_externas_requieren_csrf(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_matafuegos") as load_matafuegos, \
             patch.object(tecman, "load_comprobantes") as load_comprobantes, \
             patch.object(tecman, "load_habilitaciones") as load_habilitaciones, \
             patch.object(tecman, "enviar_alertas_matafuegos_email") as enviar_alertas:
            responses = [
                self.client.post("/admin/syh/matafuegos/mat-1/eliminar"),
                self.client.post("/admin/comprobantes/eliminar/comp-1"),
                self.client.post("/admin/habilitaciones/hab-1/eliminar"),
                self.client.post("/admin/syh/enviar-alertas-matafuegos"),
            ]

        self.assertEqual([response.status_code for response in responses], [400, 400, 400, 400])
        load_matafuegos.assert_not_called()
        load_comprobantes.assert_not_called()
        load_habilitaciones.assert_not_called()
        enviar_alertas.assert_not_called()

    def test_altas_notificaciones_y_reporte_admin_requieren_csrf_antes_de_leer(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_comprobantes") as load_comprobantes, \
             patch.object(tecman, "load_habilitaciones") as load_habilitaciones, \
             patch.object(tecman, "load_notif_admin") as load_notif_admin, \
             patch.object(tecman, "load_tickets") as load_tickets:
            responses = [
                self.client.post("/admin/comprobantes/nuevo", data={"tipo": "factura"}),
                self.client.post("/admin/habilitaciones/nuevo", data={"sucursal": "Sucursal 001"}),
                self.client.post("/admin/habilitaciones/hab-1/editar", data={"sucursal": "Sucursal 001"}),
                self.client.post("/admin/notif/notif-1/leer"),
                self.client.post("/admin/notif/leer-todas"),
                self.client.post("/admin/reporte"),
            ]

        self.assertEqual([response.status_code for response in responses], [400, 400, 400, 400, 400, 400])
        load_comprobantes.assert_not_called()
        load_habilitaciones.assert_not_called()
        load_notif_admin.assert_not_called()
        load_tickets.assert_not_called()

    def test_formularios_admin_operativos_incluyen_csrf(self):
        templates = {
            "admin_comprobantes.html": 5,
            "admin_habilitaciones.html": 3,
            "admin_panel.html": 3,
        }
        for template, expected_count in templates.items():
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertEqual(
                source.count('name="_csrf_token" value="{{ csrf_token() }}"'),
                expected_count,
                template,
            )

    def test_admin_ticket_requiere_csrf_antes_de_cargar_tickets(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_tickets") as load_tickets:
            response = self.client.post("/admin/ticket/1", data={"estado": "Cerrado"})

        self.assertEqual(response.status_code, 400)
        load_tickets.assert_not_called()

    def test_get_de_guia_sin_numero_no_muta_el_ticket(self):
        ticket = {"id": 1, "metodo_envio": "Envio desde Central"}
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_tickets", return_value=[ticket]), \
             patch.object(tecman, "_is_material_ticket", return_value=True), \
             patch.object(tecman, "_ensure_guia_interna_materiales") as ensure_guia, \
             patch.object(tecman, "save_tickets") as save_tickets:
            response = self.client.get("/admin/pedido/1/guia")

        self.assertEqual(response.status_code, 409)
        ensure_guia.assert_not_called()
        save_tickets.assert_not_called()

    def test_acciones_compras_requieren_csrf_antes_de_leer_o_mutar(self):
        with self.client.session_transaction() as session:
            session.update(compras_user="compras-test", compras_nombre="Compras Test")
        with patch.object(tecman, "load_tickets") as load_tickets, \
             patch.object(tecman, "load_stock") as load_stock, \
             patch.object(tecman, "load_comprobantes") as load_comprobantes:
            responses = [
                self.client.post("/compras/solicitud/1", data={"accion": "resolver"}),
                self.client.post("/compras/stock/add", data={"item_libre": "Insumo", "cantidad": "1"}),
                self.client.post("/compras/stock/precio", data={"item": "Insumo", "precio_unitario": "1"}),
                self.client.post("/compras/envio", data={"sucursal": "Sucursal 001"}),
                self.client.post("/compras/comprobantes/nuevo", data={"numero": "1"}),
            ]

        self.assertEqual([response.status_code for response in responses], [400, 400, 400, 400, 400])
        load_tickets.assert_not_called()
        load_stock.assert_not_called()
        load_comprobantes.assert_not_called()

    def test_formularios_compras_incluyen_csrf(self):
        templates = [
            "compras_solicitud.html",
            "compras_stock.html",
            "compras_envio_nuevo.html",
            "compras_comprobantes.html",
        ]
        for template in templates:
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertIn('name="_csrf_token" value="{{ csrf_token() }}"', source, template)

    def test_acciones_equipo_requieren_csrf_antes_de_leer_o_mutar(self):
        with self.client.session_transaction() as session:
            session.update(equipo_user="equipo-test", equipo_nombre="Equipo Test")
        with patch.object(tecman, "load_tickets") as load_tickets, \
             patch.object(tecman, "load_vehiculos_equipo") as load_vehiculos:
            responses = [
                self.client.post("/equipo/ticket/1/etapa", data={"etapa": "iniciado"}),
                self.client.post("/equipo/ticket/1/foto"),
                self.client.post("/equipo/ticket/1/nota", data={"nota": "Prueba"}),
                self.client.post("/equipo/vehiculos", data={"patente": "AA000AA"}),
                self.client.post("/equipo/vehiculos/veh-1/informe"),
            ]

        self.assertEqual([response.status_code for response in responses], [400, 400, 400, 400, 400])
        load_tickets.assert_not_called()
        load_vehiculos.assert_not_called()

    def test_fix_asignacion_ceyh_requiere_csrf_antes_de_leer_o_mutar(self):
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin")
        with patch.object(tecman, "load_tickets") as load_tickets, \
             patch.object(tecman, "save_tickets") as save_tickets:
            response = self.client.post("/admin/fix-asignacion-ceyh")

        self.assertEqual(response.status_code, 400)
        load_tickets.assert_not_called()
        save_tickets.assert_not_called()

    def test_adjuntos_de_trabajo_y_vehiculos_respetan_el_alcance(self):
        trabajos_dir = Path(self.temp.name) / "trabajos"
        trabajos_dir.mkdir()
        (trabajos_dir / "ticket.jpg").write_bytes(b"ticket")
        (trabajos_dir / "vehiculo.pdf").write_bytes(b"vehiculo")
        ticket = {
            "id": 1,
            "asignado": "Equipo Central",
            "fotos_trabajo": ["trabajos/ticket.jpg"],
            "notas": [],
        }
        vehiculos = {
            "vehiculos": [{"id": "veh-1", "informes": [{"archivo": "vehiculo.pdf"}]}],
        }

        with patch.object(tecman, "TRABAJOS_DIR", trabajos_dir), \
             patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "_load_tickets_raw", return_value=[ticket]), \
             patch.object(tecman, "_session_can_view_ticket", return_value=False), \
             patch.object(tecman, "load_vehiculos_equipo", return_value=vehiculos):
            with self.client.session_transaction() as session:
                session.update(suc_user="sucursal-test", suc_nombre="Sucursal 002")
            ticket_directo = self.client.get("/uploads/trabajos/ticket.jpg")
            ticket_alias = self.client.get("/static/uploads/trabajos/ticket.jpg")
            vehiculo_sucursal = self.client.get("/uploads/trabajos/vehiculo.pdf")

            with self.client.session_transaction() as session:
                session.clear()
                session.update(equipo_user="equipo-test", equipo_nombre="Equipo Test")
            ticket_equipo = self.client.get("/uploads/trabajos/ticket.jpg")
            vehiculo_equipo = self.client.get("/uploads/trabajos/vehiculo.pdf")

        self.assertEqual(ticket_directo.status_code, 403)
        self.assertEqual(ticket_alias.status_code, 403)
        self.assertEqual(vehiculo_sucursal.status_code, 403)
        self.assertEqual(ticket_equipo.status_code, 200)
        self.assertEqual(vehiculo_equipo.status_code, 200)
        ticket_equipo.close()
        vehiculo_equipo.close()

    def test_alta_invalida_no_escribe_adjuntos_huerfanos(self):
        uploads_dir = Path(self.temp.name) / "uploads"
        uploads_dir.mkdir()
        with self.client.session_transaction() as session:
            session.update(
                suc_user="sucursal-test",
                suc_nombre="Sucursal 001",
                _csrf_token="csrf-test",
            )
        with patch.object(tecman, "UPLOADS_DIR", uploads_dir), \
             patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "_sucursal_creation_categories", return_value={"Presupuestos": ["Reparación"]}), \
             patch.object(tecman, "_is_sucursal_cerrada", return_value=False), \
             patch.object(tecman, "_sucursal_session_can_access_value", return_value=True), \
             patch.object(tecman, "load_tickets", return_value=[]), \
             patch.object(tecman, "save_tickets") as save_tickets:
            response = self.client.post(
                "/nuevo",
                data={
                    "_csrf_token": "csrf-test",
                    "categoria": "Presupuestos",
                    "subcategoria": "Reparación",
                    "zona_afectada": "Depósito",
                    "ppto_archivo_1": (io.BytesIO(b"archivo"), "presupuesto.pdf"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(uploads_dir.iterdir()), [])
        save_tickets.assert_not_called()

    def test_formularios_equipo_incluyen_csrf(self):
        templates = {
            "equipo_ticket.html": 5,
            "equipo_vehiculos.html": 2,
        }
        for template, expected_count in templates.items():
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertEqual(
                source.count('name="_csrf_token" value="{{ csrf_token() }}"'),
                expected_count,
                template,
            )

    def test_acciones_syh_requieren_csrf_antes_de_leer_o_mutar(self):
        with patch.object(tecman, "load_tickets") as load_tickets, \
             patch.object(tecman, "load_syh") as load_syh, \
             patch.object(tecman, "load_syh_gestiones") as load_syh_gestiones, \
             patch.object(tecman, "load_matafuegos") as load_matafuegos:
            with self.client.session_transaction() as session:
                session.update(syh_user="syh-test", syh_nombre="S&H Test")
            syh_responses = [
                self.client.post("/syh/ticket/1", data={"accion": "agregar_nota_syh"}),
                self.client.post("/syh/gestion/nueva", data={"sucursal": "Sucursal 001"}),
                self.client.post("/syh/sucursal/001", data={"habilitacion": "Vigente"}),
            ]

            with self.client.session_transaction() as session:
                session.clear()
                session.update(user="auditor", nombre="Auditor", rol="admin")
            admin_responses = [
                self.client.post("/admin/syh/001", data={"habilitacion": "Vigente"}),
                self.client.post("/admin/syh/matafuegos", data={"sucursal": "Sucursal 001"}),
                self.client.post("/admin/syh/matafuegos/mat-1/vencimiento", data={"fecha_vencimiento": "2027-01-01"}),
            ]

            with self.client.session_transaction() as session:
                session.clear()
                session.update(suc_user="sucursal-test", suc_nombre="Sucursal 001")
            sucursal_response = self.client.post("/suc/syh/asistencia", data={"motivo": "Prueba"})

        self.assertEqual(
            [response.status_code for response in syh_responses + admin_responses + [sucursal_response]],
            [400, 400, 400, 400, 400, 400, 400],
        )
        load_tickets.assert_not_called()
        load_syh.assert_not_called()
        load_syh_gestiones.assert_not_called()
        load_matafuegos.assert_not_called()

    def test_formularios_syh_incluyen_csrf(self):
        templates = {
            "syh_ticket.html": 3,
            "syh_gestion_form.html": 1,
            "syh_edit.html": 1,
            "admin_syh_edit.html": 1,
            "admin_matafuegos.html": 3,
            "suc_matafuegos.html": 2,
        }
        for template, expected_count in templates.items():
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertEqual(
                source.count('name="_csrf_token" value="{{ csrf_token() }}"'),
                expected_count,
                template,
            )

    def test_tecnico_no_puede_listar_presupuestos(self):
        with self.client.session_transaction() as session:
            session.update(user="tecnico-test", nombre="Técnico", rol="tecnico")
        with patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "load_tickets") as load_tickets:
            response = self.client.get("/admin/presupuestos")

        self.assertEqual(response.status_code, 403)
        load_tickets.assert_not_called()

    def test_acciones_ceyh_requieren_csrf_antes_de_leer_o_mutar(self):
        with patch.object(tecman, "_session_auth_is_valid", return_value=True), \
             patch.object(tecman, "load_ceyh_jornadas") as load_jornadas, \
             patch.object(tecman, "load_ceyh_retiros") as load_retiros, \
             patch.object(tecman, "load_tickets") as load_tickets:
            with self.client.session_transaction() as session:
                session.update(user="auditor", nombre="Auditor", rol="admin")
            admin_responses = [
                self.client.post("/admin/ceyh/jornada/jornada-1/modificar"),
                self.client.post("/admin/ceyh/retiro", data={"ticket_id": "1"}),
                self.client.post("/admin/ceyh/jornada", data={"paradas_json": "[]"}),
                self.client.post("/admin/ceyh/jornada/jornada-1/parada/1/estado"),
                self.client.post("/admin/ceyh/jornada/jornada-1/agregar_parada"),
            ]

            with self.client.session_transaction() as session:
                session.clear()
                session.update(
                    prov_user="ceyh-test",
                    prov_nombre="CEYH",
                    prov_session_version=1,
                )
            proveedor_response = self.client.post(
                "/proveedor/ceyh/parada/jornada-1/1/estado",
                data={"estado_parada": "completado"},
            )

        self.assertEqual(
            [response.status_code for response in admin_responses + [proveedor_response]],
            [400, 400, 400, 400, 400, 400],
        )
        load_jornadas.assert_not_called()
        load_retiros.assert_not_called()
        load_tickets.assert_not_called()

    def test_formularios_ceyh_incluyen_csrf(self):
        templates = {
            "admin_ceyh.html": 5,
            "prov_panel.html": 5,
        }
        for template, expected_count in templates.items():
            source = (Path(tecman.app.root_path) / "templates" / template).read_text(encoding="utf-8")
            self.assertEqual(
                source.count('name="_csrf_token" value="{{ csrf_token() }}"'),
                expected_count,
                template,
            )

    def test_admin_actualiza_ticket_legacy_sin_observaciones(self):
        ticket = {
            "id": 100989,
            "sucursal": "Sucursal 001",
            "categoria": "Electricidad",
            "descripcion": "Prueba legacy",
            "estado": "Nuevo",
            "asignado": "Mantenimiento",
            "prioridad": 2,
        }
        with self.client.session_transaction() as session:
            session.update(user="auditor", nombre="Auditor", rol="admin", _csrf_token="csrf-test")
        with patch.object(tecman, "load_tickets", return_value=[ticket]), \
             patch.object(tecman, "save_tickets") as save_tickets:
            response = self.client.post(
                "/admin/ticket/100989",
                data={"_csrf_token": "csrf-test", "estado": "En progreso", "asignado": "Mantenimiento", "prioridad": "2"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(ticket["observaciones"], "")
        save_tickets.assert_called_once()


if __name__ == "__main__":
    unittest.main()
