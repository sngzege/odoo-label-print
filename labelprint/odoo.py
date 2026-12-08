import http.client
import xmlrpc.client
from urllib.parse import urlparse


class OdooError(Exception):
    pass


class _TimeoutTransport(xmlrpc.client.Transport):
    def __init__(self, timeout, *a, **kw):
        super().__init__(*a, **kw)
        self.timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self.timeout
        return conn


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    def __init__(self, timeout, *a, **kw):
        super().__init__(*a, **kw)
        self.timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self.timeout
        return conn


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise OdooError("Odoo adresi girilmedi.")
    if "://" not in url:
        url = "https://" + url
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


class OdooClient:
    def __init__(self, url: str, db: str, username: str, password: str, timeout: int = 60):
        self.url = normalize_url(url)
        self.db = (db or "").strip()
        self.username = username.strip()
        self.password = password
        self.timeout = timeout or 60
        self.uid = None
        self._fields: dict[str, dict] = {}

    def _proxy(self, endpoint: str):
        tr_cls = _TimeoutSafeTransport if self.url.startswith("https") else _TimeoutTransport
        return xmlrpc.client.ServerProxy(
            f"{self.url}/xmlrpc/2/{endpoint}",
            allow_none=True,
            transport=tr_cls(self.timeout),
        )

    def login(self) -> int:
        try:
            if not self.db:
                dbs = self._proxy("db").list()
                if len(dbs) != 1:
                    raise OdooError("Veritabanı adı belirtilmeli (config.ini > [odoo] db).")
                self.db = dbs[0]
            uid = self._proxy("common").authenticate(self.db, self.username, self.password, {})
        except xmlrpc.client.Fault as e:
            raise OdooError(f"Odoo hatası: {e.faultString.strip().splitlines()[-1]}") from e
        except (OSError, http.client.HTTPException, xmlrpc.client.ProtocolError) as e:
            raise OdooError(f"Odoo sunucusuna bağlanılamadı: {e}") from e
        if not uid:
            raise OdooError("Kullanıcı adı veya şifre hatalı.")
        self.uid = uid
        self._object = self._proxy("object")
        return uid

    def call(self, model: str, method: str, *args, **kwargs):
        if self.uid is None:
            raise OdooError("Oturum açılmadı.")
        try:
            return self._object.execute_kw(
                self.db, self.uid, self.password, model, method, list(args), kwargs
            )
        except xmlrpc.client.Fault as e:
            msg = e.faultString.strip().splitlines()[-1] if e.faultString else str(e)
            raise OdooError(f"{model}.{method}: {msg}") from e
        except (OSError, http.client.HTTPException, xmlrpc.client.ProtocolError) as e:
            raise OdooError(f"Bağlantı hatası: {e}") from e

    def search_read(self, model, domain, fields, **kw):
        return self.call(model, "search_read", domain, fields=fields, **kw)

    def read(self, model, ids, fields):
        if not ids:
            return []
        return self.call(model, "read", list(ids), fields)

    def fields(self, model: str) -> dict:
        if model not in self._fields:
            self._fields[model] = self.call(
                model, "fields_get", attributes=["type", "relation", "string"]
            )
        return self._fields[model]
