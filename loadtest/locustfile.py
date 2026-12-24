"""Locust load test:  pip install locust && locust -f loadtest/locustfile.py --host http://localhost:8080"""

import os
import uuid

from locust import HttpUser, between, task


class HivestoreUser(HttpUser):
    wait_time = between(0.2, 1.0)

    def on_start(self):
        name = f"load-{uuid.uuid4().hex[:10]}"
        r = self.client.post("/api/auth/register", json={"username": name, "password": "load-test-pass"})
        self.headers = {"Authorization": f"Bearer {r.json()['token']}"}
        self.files: list[int] = []

    @task(1)
    def upload(self):
        r = self.client.put(
            "/api/files", params={"name": "blob.bin"}, data=os.urandom(512 * 1024), headers=self.headers
        )
        if r.status_code == 201:
            self.files.append(r.json()["id"])

    @task(3)
    def download(self):
        if self.files:
            self.client.get(
                f"/api/files/{self.files[-1]}/download", headers=self.headers, name="/api/files/[id]/download"
            )

    @task(1)
    def state(self):
        self.client.get("/api/state", headers=self.headers)
