from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0028_merge_platform_updates")]

    operations = [
        migrations.AlterField(
            model_name="analysistask",
            name="task_type",
            field=models.CharField(
                choices=[
                    ("proteomics", "蛋白组学"),
                    ("case_link", "医案药理关联"),
                    ("network", "网络药理"),
                    ("visualization", "R 图表"),
                    ("research_assistant", "科研助手"),
                    ("text_analysis", "证候与方药规则分析"),
                    ("case_visualization", "医案可视化"),
                ],
                max_length=20,
            ),
        ),
    ]
