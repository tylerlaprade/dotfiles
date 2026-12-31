import { defineHexConfig } from "@hex/commands";

export default defineHexConfig({
  transformations: {
    "dotfiles-word": {
      name: "dotfiles",
      description:
        'Parakeet writes "dotfiles" as ".files", often glued to the word before',
      transform: (text: string): string =>
        text
          .replace(/(\S)\.files\b/g, "$1 dotfiles")
          .replace(/(^|\s)\.files\b/g, "$1dotfiles"),
    },
  },
});
