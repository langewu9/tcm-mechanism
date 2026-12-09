from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("case_rag", "0003_fibrosis_visit_category")]

    operations = [
        migrations.AlterField(
            model_name="casecorpusdocument",
            name="category",
            field=models.CharField(
                max_length=16,
                choices=[
                    ("pulmonary", "肺系"),
                    ("fibrosis_test", "肺纤维化"),
                    ("stroke", "脑系"),
                    ("stomach", "脾胃系"),
                    ("pharyngitis", "咽喉病"),
                    ("general", "综合"),
                ],
            ),
        ),
    ]
