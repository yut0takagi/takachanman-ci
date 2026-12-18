import { mkdirSync, writeFileSync } from "node:fs";
import { sum } from "./sum.js";

mkdirSync("dist", { recursive: true });
writeFileSync("dist/out.txt", String(sum(1, 2)));
