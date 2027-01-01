import app.main as main


class FakeConnection:
    def __init__(self):
        self.closed = False
        self.committed = False

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def test_chat_connection_helper_closes_connection(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(main.psycopg2, "connect", lambda *args, **kwargs: connection)
    with main._connect_chat():
        pass
    assert connection.closed
    assert connection.committed
