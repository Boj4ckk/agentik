---
name: tests-react
description: Règles pour écrire des tests React/TypeScript avec Vitest et Testing Library — tester ce que l'utilisateur voit, quoi simuler, asynchrone et minuteries. À charger avant d'écrire ou de relire un test frontend React.
---

# Tests d'une interface React

## Tester ce que l'utilisateur voit et fait

Un test rend le composant, agit comme un utilisateur, et vérifie ce qui est affiché.
Il ne lit ni l'état interne, ni les props d'un enfant, ni le nombre de rendus : ce
sont des détails que l'implémenteur doit pouvoir changer.

```tsx
it('shows the scheduled slot after confirming', async () => {
  const user = userEvent.setup()
  render(<ScheduleDialog clip={clip} />)

  await user.click(screen.getByRole('button', { name: /schedule/i }))

  expect(await screen.findByText(/scheduled for jan 4/i)).toBeInTheDocument()
})
```

## Cibler un élément, dans cet ordre

1. `getByRole` avec son nom accessible : `getByRole('button', { name: /submit/i })` ;
2. `getByLabelText` pour un champ de formulaire ;
3. `getByPlaceholderText`, seulement s'il n'y a pas de libellé ;
4. `getByText` pour un contenu non interactif, `getByDisplayValue` pour un champ déjà rempli ;
5. `getByAltText`, `getByTitle` ;
6. `getByTestId` en dernier recours, quand ni le rôle ni le texte ne conviennent
   (texte dynamique, par exemple).

Jamais de classe CSS, de sélecteur de structure ni de `container.querySelector` : ils
cassent à la première passe de style. Si aucun rôle ne permet d'atteindre l'élément,
c'est souvent un défaut d'accessibilité à signaler.

- `getBy*` : l'élément doit être là maintenant.
- `findBy*` : il arrivera (attente incluse).
- `queryBy*` : uniquement pour affirmer une absence
  (`expect(screen.queryByText(...)).not.toBeInTheDocument()`).
- Disparition : `await waitForElementToBeRemoved(() => screen.queryByText(...))`.

## Agir

- `const user = userEvent.setup()` **avant** le rendu, puis
  `await user.click / type / keyboard`. `userEvent` simule l'interaction complète
  (focus, frappes, vérification que l'élément est visible et actif) ; `fireEvent`
  n'envoie qu'un événement isolé. Ne recours à `fireEvent` que pour une interaction
  que `userEvent` ne sait pas décrire, et dis-le en commentaire.
- N'appelle jamais un gestionnaire à la main (`props.onClick()`) : passe par l'élément.

## Quoi simuler

Seulement ce qui sort de l'interface : réseau, horloge, API du navigateur absentes de jsdom.

- **Le réseau à sa frontière** : intercepte la requête HTTP (MSW si le projet l'a,
  sinon le client HTTP du projet en un seul point). Ne remplace pas le hook ou le
  service par un `vi.mock` : tu ne testerais plus que leur doublure.
- **Jamais le composant testé ni ses enfants**, sauf un enfant lourd et sans rapport
  avec le critère (lecteur vidéo, carte, éditeur).
- **Erreurs comprises** : réponse 500, réseau coupé, réponse lente, liste vide.
- Rends le composant avec ses vrais fournisseurs (routeur, store, i18n), par la
  fonction de rendu du projet s'il en a une.
- Remets tout à zéro après chaque test : `vi.restoreAllMocks()`, store réinitialisé.

## Asynchrone et minuteries

- Attends un changement affiché (`findBy*`, `waitFor`), jamais un délai fixe.
- Dans `waitFor`, la fonction doit **lever** tant que la condition n'est pas remplie
  (une assertion `expect`) : renvoyer `false` ne relance rien. Elle est rejouée
  plusieurs fois, donc une seule assertion et aucun effet de bord.
- Minuteries : `vi.useFakeTimers()` avec
  `userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`. Sans ce réglage,
  `user.click` ne se termine jamais ; ne règle pas `delay: null` à la place.
  En fin de test, dans `afterEach` : `vi.runOnlyPendingTimers()` puis
  `vi.useRealTimers()`, sinon des tâches planifiées ne s'exécutent jamais et les
  fausses minuteries fuient dans le test suivant.
- Un avertissement `act(...)` signale une mise à jour que le test n'a pas attendue :
  attends son effet visible, ne l'enveloppe pas pour le faire taire.

## Critères de charge

Un critère comme « une seule requête à l'ouverture » ou « la recherche n'appelle le
serveur qu'à la fin de la saisie » se teste, et doit l'être.

- **Compte les requêtes à la frontière du réseau** : celles que l'interception a
  reçues, jamais un `toHaveBeenCalled` sur un hook ou un service interne.
- **Prouve que le compte ne dépend pas du volume** : le même test avec 1 élément et
  avec 50, et le même nombre de requêtes. Un test à un seul élément ne voit pas une
  requête par ligne.
- **Rien n'est relancé sans raison** : un nouveau rendu du parent ou un retour sur
  l'écran ne renvoie pas la requête, si le critère le dit.
- **Double clic** : deux clics rapprochés sur une action n'envoient qu'une requête.
- **Saisie** : avec les fausses minuteries, plusieurs frappes rapprochées n'envoient
  qu'une requête, après le délai prévu.
- **Réponses dans le désordre** : quand deux requêtes se suivent et que la première
  répond en dernier, l'écran affiche le résultat de la seconde.
- **Longue liste** : fournis plus d'éléments que la page ou la fenêtre visible et
  vérifie le nombre d'éléments réellement rendus, puis l'accès à la suite.
- **Pas de durée ni de nombre de rendus mesurés dans un test** : ils dépendent de la
  machine et de la version de React. Ils se mesurent à part, contre le commit de base.

## Forme

- Un comportement par test, décrit du point de vue de l'utilisateur.
- Pas de `toMatchSnapshot` sur un rendu entier : il échoue à chaque changement et
  personne ne le relit. Affirme le fait précis que le critère demande.
- `toBeInTheDocument`, `toBeDisabled`, `toHaveValue`, `toHaveAccessibleName` plutôt
  qu'une lecture d'attribut à la main.
- Types : pas de `as any` pour fabriquer une donnée ; une fabrique typée par objet de test.

## Pièges

- **Texte traduit** : cible par rôle et motif insensible à la casse, ou fixe la
  langue dans le rendu de test.
- **Mode strict** : les effets de montage tournent deux fois en développement ;
  n'affirme pas « appelé une fois » sur un effet de montage.
- **jsdom ne met rien en page** : dimensions, défilement, médias et `IntersectionObserver`
  n'y existent pas. Un critère visuel se vérifie dans un vrai navigateur, pas ici.
- **Nom du fichier** : reprends le suffixe que le projet réserve aux tests gelés
  (`.spec.tsx` ou `.test.tsx`) et place le test à côté du module s'ils sont co-localisés.

## Sources

Recoupé le 2026-12-15 avec la documentation Testing Library : ordre des requêtes
(`queries/about`), `user-event` v14 (introduction, option `advanceTimers`), `waitFor`,
fausses minuteries, apparition et disparition (`https://testing-library.com/docs/`).
