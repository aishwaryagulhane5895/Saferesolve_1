"""Run dbt through Python instead of the pip-generated dbt.exe launcher.

Windows Defender blocks .venv\\Scripts\\dbt.exe on this PC (an unsigned launcher), and
dbt-core has no `python -m dbt`. This calls dbt's own entry point, so it behaves exactly
like the dbt command, with the same arguments and exit code:

    .\\.venv\\Scripts\\python host\\dbt_run.py --version
    cd host\\olist_dbt; ..\\..\\.venv\\Scripts\\python ..\\dbt_run.py build --target local

host/archive_run.py and host/check_incremental.py run dbt this way too.
"""
import sys

from dbt.cli.main import cli

if __name__ == "__main__":
    sys.argv[0] = "dbt"   # dbt's help and error messages then name the command "dbt"
    sys.exit(cli())
