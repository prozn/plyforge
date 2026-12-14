// The app's two kinds of link. Each sets only the underline; weight and colour come
// from the text's role, such as a table row's medium-weight name.

/** A link inside a sentence: always underlined, since nothing else marks it as one. */
export const inlineLink = "underline underline-offset-3";

/** A link that names a row or an item: underlined on hover, as its place marks it. */
export const itemLink = "underline-offset-3 hover:underline";
