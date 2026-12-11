# coding: utf-8
"""Point d'entrée WSGI en local (python -m waitress wsgi:application, etc.).

Sur PythonAnywhere, c'est le fichier /var/www/<pseudo>_pythonanywhere_com_wsgi.py qui est exécuté
(voir zevyk_pythonanywhere_com_wsgi.py) : il fait la même chose, avec le retour automatique en plus.
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

import updater  # noqa: E402
from hub import create_app  # noqa: E402

# L'amorceur se place devant l'application : /api/update* lui appartient, tout le reste passe à Flask.
application = updater.wrap(create_app(), ROOT)
