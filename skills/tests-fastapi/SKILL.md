---
name: tests-fastapi
description: Règles pour écrire des tests pytest d'une API FastAPI — niveau du test, quoi simuler, isolation des données, pièges async. À charger avant d'écrire ou de relire un test backend Python/FastAPI.
---

# Tests d'une API FastAPI

## Tester au niveau HTTP

Un test d'acceptation envoie une requête à l'application et vérifie la réponse :
code, corps, en-têtes utiles. Il ne teste pas une fonction interne, pour que
l'implémenteur reste libre de son découpage.

```python
def test_schedule_clip_returns_201_and_slot(client, validated_clip):
    response = client.post(f"/clips/{validated_clip.id}/schedule", json={"slot": "2027-01-04T18:00:00Z"})

    assert response.status_code == 201
    assert response.json()["slot"] == "2027-01-04T18:00:00Z"
```

- **`TestClient` par défaut, dans un test `def` ordinaire**, sans `await` : c'est la
  voie de la documentation, même quand les routes sont `async`.
- **`httpx.AsyncClient(transport=ASGITransport(app=app))` seulement si le test doit
  être `async`**, par exemple pour interroger la base avec une bibliothèque
  asynchrone après la requête. `TestClient` ne fonctionne pas dans un test `async`.
- Vérifie le **code HTTP exact** et les champs que le critère nomme. Pas de
  `assert response.ok` ni de comparaison du corps entier, qui casse au premier champ ajouté.
- Chaque route a aussi ses refus : non authentifié (401), pas le droit (403),
  introuvable (404), entrée invalide (422).

## Quoi simuler

Seulement ce qui sort du système : fournisseur externe, horloge, hasard, envoi réel.

- **Remplace par `app.dependency_overrides`**, pas par `mock.patch` sur un chemin
  interne. Le patch casse dès que le code est déplacé, et l'implémenteur n'aura pas
  le droit de corriger ton test. L'override vaut partout où la dépendance sert :
  route, décorateur, `include_router`.
- **Un fournisseur appelé en HTTP se simule au transport** : donne au client HTTP de
  l'app un `httpx.MockTransport` qui renvoie la réponse voulue. Tout le code du
  projet s'exécute, seule la réponse du réseau est fausse.
- **Ne simule jamais le code que le critère décrit.** Un test qui remplace le service
  puis vérifie que la route l'a appelé ne prouve rien.
- **Simule la réponse du fournisseur, erreurs comprises** : délai dépassé, 5xx, 429,
  corps inattendu. C'est là que sont les bugs.
- **Préfère un faux à un mock** : une petite classe en mémoire qui se comporte comme
  le vrai, plutôt qu'un `MagicMock` qui accepte n'importe quel appel.
- Horloge : celle que le projet utilise déjà (`freezegun`, `time-machine`), jamais de `sleep`.
- Retire les overrides après chaque test, y compris quand une assertion échoue :
  dans la fin de la fixture ou un `finally` (`app.dependency_overrides = {}`).

## Fixtures et données

- Une fixture par ressource, portée `function` par défaut. Une portée plus large
  seulement pour ce qui est coûteux et jamais modifié.
- **Chaque test crée ses données et les supprime**, avec des identifiants uniques
  (`uuid4`). La base peut être partagée avec d'autres agents au même moment : ne
  compte pas les lignes d'une table, ne suppose pas qu'elle est vide, ne la vide pas.
- `pytest.mark.parametrize` pour les variantes d'un même comportement, avec des `id` lisibles.

## Critères de charge

Un critère comme « deux requêtes quel que soit le nombre d'éléments » ou « la liste
est paginée » se teste, et doit l'être : c'est le seul moyen qu'il tienne dans le temps.

- **Compte à la frontière** : les requêtes reçues par le `MockTransport`, les appels
  reçus par le faux du fournisseur ou de la base. Jamais un `assert_called` sur une
  fonction interne.
- **Prouve que le compte ne dépend pas du volume** : le même test avec 1 élément et
  avec 50 (`parametrize`), et le même nombre d'appels attendu dans les deux cas. Un
  test à un seul élément ne voit pas un appel par élément.
- **Pagination** : crée plus d'éléments que la taille de page et vérifie la taille de
  la réponse et l'accès à la page suivante.
- **Écriture rejouable** : envoie deux fois la même requête et vérifie qu'il n'y a
  qu'un effet.
- **Pas de durée mesurée dans un test** (`assert elapsed < 0.2`) : elle dépend de la
  machine et rend le test instable. La durée se mesure à part, contre le commit de base.

## Forme

- Un comportement par test, nommé `test_<quoi>_<condition>_<résultat>`.
- Trois blocs séparés par une ligne vide : préparer, agir, vérifier.
- Pas de logique dans un test (boucle, condition) : elle cache des cas non exécutés.
- Pas de valeur magique sans nom quand elle porte le sens du test.
- `pytest.raises(MonErreur, match="...")` : toujours le type précis, jamais `Exception`.

## Pièges

- **Marqueur des tests `async`** : la documentation FastAPI utilise
  `@pytest.mark.anyio` ; beaucoup de projets utilisent `pytest-asyncio`
  (`@pytest.mark.asyncio`, ou rien en `asyncio_mode = "auto"`). Reprends celui du
  projet, et vérifie dans la sortie du lanceur que ton test a bien été exécuté.
- **Démarrage de l'app** : les ressources créées au démarrage n'existent que dans
  `with TestClient(app) as client`. Avec `AsyncClient`, le démarrage n'est pas joué :
  il faut `LifespanManager` (paquet `asgi-lifespan`) s'il est déjà installé.
- **Override d'une dépendance de démarrage** : à poser avant d'entrer dans le
  `with TestClient(app)`, car elle est résolue au démarrage.
- **`RuntimeError: Task attached to a different loop`** : un objet lié à une boucle
  d'événements a été créé hors d'une fonction `async`. Crée-le dans la fixture `async`.
- **Tâches de fond** : vérifie leur effet, pas qu'elles ont été planifiées.
- **Ordre** : un test qui ne passe que lancé après un autre est faux. Lance le tien seul.

## Sources

Recoupé le 2026-12-15 avec la documentation FastAPI : Testing, Async Tests, Testing
Dependencies with Overrides, Testing Lifespan Dependencies
(`https://fastapi.tiangolo.com/tutorial/testing/` et pages `advanced/`). Si le skill
officiel `fastapi` du paquet installé contredit un point d'API, c'est lui qui a raison.
