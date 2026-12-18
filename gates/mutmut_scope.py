"""mutmut_scope.py — où tombent les mutants que mutmut VA générer, sans rien lancer.

Lancé par gate_mutation.py DANS l'environnement de mutmut (même commande que
`python -m mutmut`), depuis la copie jetable du backend : mutmut n'a pas de
commande « générer seulement », et sa génération ne sait pas se restreindre à
des lignes. On lui demande donc, par son API, les mutants de chaque fichier et
la plage de lignes source de chacun ; la gate ne fera ensuite exécuter que ceux
qui tombent sur une ligne ajoutée.

Dépend de deux fonctions internes de mutmut (vérifié sur 3.10.0). Si elles
changent, ce script échoue et la gate se replie : elle exécute tous les mutants
des fichiers touchés et filtre le résultat par ligne.

Usage : python mutmut_scope.py <fichier relatif au backend>…
Sortie (dernière ligne) : {"<fichier>": {"<nom du mutant>": [première ligne, dernière ligne]}}
"""

import json
import sys
from pathlib import Path

from mutmut.mutation.file_mutation import mutate_file_contents
from mutmut.utils.format_utils import get_mutant_name

out = {}
for f in sys.argv[1:]:
    mutated = mutate_file_contents(f, Path(f).read_text(encoding="utf-8"), None, set())
    out[f] = {
        get_mutant_name(Path(f), name): [span.start_line, span.end_line]
        for name, span in mutated.source_span_by_mutant_name.items()
    }
print(json.dumps(out))
