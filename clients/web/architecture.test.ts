import { readFileSync } from "node:fs"
import { relative, resolve } from "node:path"
import ts from "typescript"
import { expect, it } from "vitest"

it("keeps application imports acyclic, including type-only imports", () => {
  const root = import.meta.dirname
  const config = ts.readConfigFile(
    resolve(root, "tsconfig.app.json"),
    ts.sys.readFile
  )
  const { options, fileNames } = ts.parseJsonConfigFileContent(
    config.config,
    ts.sys,
    root
  )
  const modules = new Set(
    fileNames.filter((file) => !/\.(test|spec)\.tsx?$|\.d\.ts$/.test(file))
  )
  expect(modules.size).toBeGreaterThan(0)
  const checked = new Set<string>()
  const visiting: string[] = []

  function visit(file: string) {
    if (checked.has(file)) return
    const start = visiting.indexOf(file)
    if (start >= 0) {
      const cycle = [...visiting.slice(start), file].map((path) =>
        relative(root, path)
      )
      throw new Error(cycle.join(" → "))
    }
    visiting.push(file)
    const { importedFiles } = ts.preProcessFile(ts.sys.readFile(file)!)
    for (const specifier of importedFiles) {
      const module = ts.resolveModuleName(
        specifier.fileName,
        file,
        options,
        ts.sys
      ).resolvedModule
      if (module && modules.has(module.resolvedFileName))
        visit(module.resolvedFileName)
    }
    visiting.pop()
    checked.add(file)
  }

  for (const file of modules) visit(file)
})

it("builds the Docker image with the Bun version pinned for development and CI", () => {
  const manifest = JSON.parse(
    readFileSync(new URL("./package.json", import.meta.url), "utf8")
  )
  const dockerfile = readFileSync(new URL("./Dockerfile", import.meta.url), "utf8")
  const bun = /^COPY --from=oven\/bun:([^\s]+) /m.exec(dockerfile)
  expect(bun).toBeTruthy()
  expect(`bun@${bun?.[1]}`).toBe(manifest.packageManager)
})
