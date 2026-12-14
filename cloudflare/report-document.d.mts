export type Block={kind:"heading";level:1|2|3;text:string}|{kind:"paragraph";text:string}|{kind:"table";columns:string[];rows:string[][]};
export function humanize(value:unknown):string;
export function scalar(value:unknown):string;
export function reportDocument(report:unknown):Block[];
export function documentMarkdown(blocks:Block[]):string;
export function documentHtml(blocks:Block[]):string;
