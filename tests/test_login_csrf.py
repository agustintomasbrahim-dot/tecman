import unittest

import app as tecman


class LoginCsrfTests(unittest.TestCase):
    ROUTES = ("/compras/login", "/equipo/login", "/syh/login")

    def setUp(self):
        tecman.app.config.update(TESTING=True)
        self.client = tecman.app.test_client()

    def test_login_forms_include_csrf_token(self):
        for route in self.ROUTES:
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'name="_csrf_token"', response.data)

    def test_login_posts_without_valid_csrf_are_rejected(self):
        for route in self.ROUTES:
            with self.subTest(route=route):
                response = self.client.post(
                    route,
                    data={"usuario": "usuario-inexistente", "password": "incorrecta"},
                )
                self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
