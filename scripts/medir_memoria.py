"""Pico de memória do app abrindo com todos os dados e trocando o filtro de ano. Falha acima do limite em MB.

    python scripts/medir_memoria.py 1000

O app já caiu por falta de memória no Streamlit Community Cloud ("End of Service"), e cada mês novo pesa.
"""
import resource
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

at = AppTest.from_file(str(RAIZ / "app.py"), default_timeout=300).run()
anos = at.multiselect(key="f_ano").options
at.multiselect(key="f_ano").set_value(anos[:-1]).run()
at.multiselect(key="f_ano").set_value(anos).run()
if at.exception:
    sys.exit(f"o app falhou: {[e.value for e in at.exception]}")
pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
print(f"pico de memória: {pico} MB")
if len(sys.argv) > 1 and pico > int(sys.argv[1]):
    sys.exit(f"acima do limite de {sys.argv[1]} MB: reduza os dados carregados antes de publicar")
