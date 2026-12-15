from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

from apps.core.models import AnalysisTask
from apps.core.services.docking import dock_batch


class DockingTests(APITestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        storage = override_settings(STORAGES={
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage",
                        "OPTIONS": {"location": work.name}},
        })
        storage.enable()
        self.addCleanup(storage.disable)
        self.client.force_authenticate(get_user_model().objects.create_user(username="docking-user"))

    def submit(self, count):
        payload = {"receptor": SimpleUploadedFile("receptor.pdb", b"receptor"),
                   "ligands": [SimpleUploadedFile(f"ligand-{i}.sdf", b"ligand") for i in range(count)]}
        for axis in "xyz":
            payload[f"center_{axis}"] = 0
            payload[f"size_{axis}"] = 20
        return self.client.post("/api/v1/research/docking/", payload, format="multipart")

    @patch("apps.core.views.docking.dock_batch.delay")
    def test_only_owner_can_load_receptor(self, enqueue):
        job_id = self.submit(1).data["id"]
        path = f"/api/v1/research/docking/{job_id}/receptor/"
        response = self.client.get(path)
        self.assertEqual(b"".join(response.streaming_content), b"receptor")
        self.client.force_authenticate(get_user_model().objects.create_user(username="another-user"))
        self.assertEqual(self.client.get(path).status_code, 404)

    @patch("apps.core.views.docking.dock_batch.delay")
    def test_full_batch_rejects_extra_file(self, enqueue):
        response = self.submit(30)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.submit(31).status_code, 400)
        enqueue.assert_called_once_with(response.data["id"])

    @patch("apps.core.views.docking.dock_batch.delay")
    def test_each_ligand_runs_once_in_order_even_after_invalid_input(self, enqueue):
        job_id = self.submit(3).data["id"]
        success = {"status": "succeeded", "modes": 1, "affinity": -4.0}
        def prepare_receptor(_key, work, *_args, **_kwargs):
            receptor = Path(work) / "receptor.pdbqt"
            receptor.write_text("ATOM      1  C   ALA A   1       0.000   0.000   0.000  1.00  0.00     0.000 C\n")
            return receptor
        with (patch("apps.core.services.docking.command", return_value="Vina"),
              patch("apps.core.services.docking.prepare", side_effect=prepare_receptor),
              patch("apps.core.services.docking.dock_one",
                    side_effect=[success, ValueError("invalid ligand"), success]) as single):
            dock_batch.run(job_id)
            dock_batch.run(job_id)
        self.assertEqual([call.args[3] for call in single.call_args_list], [0, 1, 2])
        task = AnalysisTask.objects.get(pk=job_id)
        self.assertEqual(task.progress, 100)
        self.assertEqual([row["status"] for row in task.result["ligands"]],
                         ["succeeded", "failed", "succeeded"])
