from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("case_rag", "0002_general_and_document_source")]

    operations = [
        migrations.AlterField(
            model_name="casecorpusdocument",
            name="category",
            field=models.CharField(
                max_length=16,
                choices=[
                    ("pulmonary", "肺系疾病"),
                    ("fibrosis_test", "肺纤维化医案（诊次复核）"),
                    ("stroke", "中风"),
                    ("stomach", "胃病"),
                    ("pharyngitis", "咽炎"),
                    ("general", "综合"),
                ],
            ),
        ),
    ]
