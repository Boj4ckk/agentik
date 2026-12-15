// complexity_front.mjs — complexité cyclomatique des fonctions TS/TSX, calculée
// par la règle `complexity` d'ESLint elle-même. Cette règle ne signale que
// l'en-tête d'une fonction : on l'enveloppe pour lire le nœud qu'elle signale,
// et donc les bornes (début, fin) dont le CRAP a besoin. Aucune complexité
// n'est recalculée ici.
//
// Se lance DEPUIS le dossier frontend du projet (cwd) : ESLint, son parseur
// TypeScript et les fichiers sont ceux du projet, pas ceux d'agentik.
//
// Usage  : node complexity_front.mjs [--ref <commit>] <fichier…>
//          (chemins relatifs au dossier frontend ; --ref mesure la version de
//           ces mêmes fichiers AU commit donné, pour le cliquet de gate_cx)
// Sortie : JSON [{path, name, complexity, start, end}]
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import path from 'node:path'

const FRONT = process.cwd()
const require = createRequire(path.join(FRONT, 'package.json'))
let ESLint, builtinRules, tseslint
try {
  ;({ ESLint } = require('eslint'))
  ;({ builtinRules } = require('eslint/use-at-your-own-risk'))
  tseslint = require('typescript-eslint')
} catch (e) {
  process.stderr.write(`eslint ou typescript-eslint introuvable depuis ${FRONT} : ${e.message}\n`)
  process.exit(3)
}

const found = []
const complexity = builtinRules.get('complexity')
const measured = {
  meta: complexity.meta,
  create(context) {
    const spy = Object.create(context, {
      report: {
        value: ({ node, data }) =>
          found.push({
            path: path.relative(FRONT, context.filename),
            name: data.name,
            complexity: Number(data.complexity),
            start: node.loc.start.line,
            end: node.loc.end.line,
          }),
      },
    })
    return complexity.create(spy)
  },
}

const eslint = new ESLint({
  cwd: FRONT,
  overrideConfigFile: true, // n'hérite pas de la config du projet : seule la mesure tourne
  overrideConfig: [
    {
      files: ['**/*.{ts,tsx}'],
      languageOptions: { parser: tseslint.parser, parserOptions: { ecmaFeatures: { jsx: true } } },
      plugins: { measure: { rules: { complexity: measured } } },
      rules: { 'measure/complexity': ['error', 0] }, // seuil 0 : chaque fonction est signalée
    },
  ],
})

// Un fichier qu'ESLint ne sait pas analyser ne doit pas compter pour « aucune
// fonction » : erreur fatale (hors version de base, où il sera vu comme nouveau).
const fatal = (results) =>
  results.flatMap((r) => r.messages.filter((m) => m.fatal).map((m) => `${r.filePath}:${m.line} ${m.message}`))

const args = process.argv.slice(2)
if (args[0] === '--ref') {
  // Version du commit donné : `lintText` avec le VRAI chemin, pour que la règle
  // rapporte les mêmes `path` qu'une mesure sur disque. Un fichier absent du
  // commit (créé depuis) ne contribue rien : ses fonctions seront nouvelles.
  const [, ref, ...files] = args
  // dossier frontend relatif à la racine git, ex. `frontend-react/`
  const prefix = execFileSync('git', ['rev-parse', '--show-prefix'], { cwd: FRONT, encoding: 'utf-8' }).trim()
  for (const file of files) {
    let source
    try {
      source = execFileSync('git', ['show', `${ref}:${prefix}${file}`], {
        cwd: FRONT,
        encoding: 'utf-8',
        maxBuffer: 64 * 1024 * 1024,
        stdio: ['ignore', 'pipe', 'ignore'],
      })
    } catch {
      continue
    }
    await eslint.lintText(source, { filePath: path.join(FRONT, file) })
  }
} else {
  const errors = fatal(await eslint.lintFiles(args))
  if (errors.length) {
    process.stderr.write(`fichier(s) non analysable(s) :\n${errors.join('\n')}\n`)
    process.exit(4)
  }
}
process.stdout.write(JSON.stringify(found))
