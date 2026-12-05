import { defineConfig } from 'oxfmt';

export default defineConfig({
  "printWidth": 100,
  "singleQuote": true,
  "trailingComma": "es5",
  "sortImports": {
    "sortSideEffects": true,
    "newlinesBetween": false,
    "customGroups": [
      {
        "groupName": "css_modules",
        "elementNamePattern": [
          "**/*.module.css"
        ]
      },
      {
        "groupName": "local_css",
        "elementNamePattern": [
          "./**/*.css",
          "../**/*.css"
        ]
      },
      {
        "groupName": "package_styles",
        "elementNamePattern": [
          "**/styles.css",
          "**/styles.layer.css"
        ]
      },
      {
        "groupName": "dayjs",
        "elementNamePattern": [
          "dayjs",
          "dayjs/**"
        ]
      },
      {
        "groupName": "react",
        "elementNamePattern": [
          "react"
        ]
      },
      {
        "groupName": "next",
        "elementNamePattern": [
          "next",
          "next/**"
        ]
      },
      {
        "groupName": "root_alias",
        "elementNamePattern": [
          "@/**"
        ]
      }
    ],
    "groups": [
      "package_styles",
      {
        "newlinesBetween": true
      },
      "dayjs",
      "react",
      "next",
      "builtin",
      "external",
      "root_alias",
      "parent",
      "sibling",
      "index",
      "css_modules",
      "local_css",
      "unknown"
    ]
  },
  "sortPackageJson": false,
  "ignorePatterns": [
    "*.d.ts",
    "*.mdx",
    "*.md",
    "packages/*/*/styles.css",
    "packages/*/*/styles.layer.css",
    "packages/*/*/styles/*.css",
    "docs/.next",
    "docs/out"
  ]
});
