// The rule settings behind conventions.md. Every rule is an error: legacy code is
// handled by the ratchet baseline in slop.py, never by lowering a severity here.
// slopkit/conventions-map.json says which convention each rule enforces.

const ERROR = "error";

const MAX_FUNCTION_LINES = 60;
const MAX_FILE_LINES = 400;
const MAX_COMPLEXITY = 10;
const MAX_PARAMS = 4;
const MAX_DEPTH = 2;
const MAX_NESTED_CALLBACKS = 2;
const MAX_NESTED_CALLBACKS_IN_TESTS = 4;
const ALLOWED_NUMBERS = [-1, 0, 1, 2];
const VAGUE_NAMES = ["data", "info", "tmp", "obj", "handle", "check", "process", "fetchData"];
const COUNTED_LINES = { skipBlankLines: true, skipComments: true };
const REACT_BASE_CLASS = "/^(Component|PureComponent)$/";
// React has no hook for catching render errors, so a class with one of these methods is allowed.
const NOT_AN_ERROR_BOUNDARY = ":not(:has(MethodDefinition[key.name=/^(componentDidCatch|getDerivedStateFromError)$/]))";
const CLASS_COMPONENT_MESSAGE = "Class components are not allowed. Write a function component and use hooks for state.";
// node:test awaits the promises that test() and describe() return, so a test file does not have to.
const NODE_TEST_CALLS = { from: "package", package: "node:test", name: ["test", "it", "describe", "suite"] };
// The strict preset also bans numbers in template literals. `${count} items` is plain, so numbers are allowed.
const TEMPLATE_VALUES = {
  allowAny: false,
  allowBoolean: false,
  allowNever: false,
  allowNullish: false,
  allowNumber: true,
  allowRegExp: false,
};

const typeSafetyRules = {
  "@typescript-eslint/no-explicit-any": ERROR,
  "@typescript-eslint/no-unsafe-assignment": ERROR,
  "@typescript-eslint/no-unsafe-call": ERROR,
  "@typescript-eslint/no-unsafe-member-access": ERROR,
  "@typescript-eslint/no-unsafe-return": ERROR,
  "@typescript-eslint/no-unsafe-argument": ERROR,
  "@typescript-eslint/consistent-type-definitions": [ERROR, "interface"],
  "@typescript-eslint/no-non-null-assertion": ERROR,
  "@typescript-eslint/explicit-module-boundary-types": ERROR,
  "@typescript-eslint/restrict-template-expressions": [ERROR, TEMPLATE_VALUES],
  "@typescript-eslint/ban-ts-comment": [
    ERROR,
    { "ts-expect-error": true, "ts-ignore": true, "ts-nocheck": true, "ts-check": false },
  ],
};

const importRules = {
  "import-x/order": [
    ERROR,
    { groups: [["builtin", "external"], "internal", ["parent", "sibling", "index"]] },
  ],
  "import-x/no-self-import": ERROR,
  "import-x/no-cycle": ERROR,
};

const sizeAndShapeRules = {
  "max-lines-per-function": [ERROR, { max: MAX_FUNCTION_LINES, ...COUNTED_LINES }],
  "max-lines": [ERROR, { max: MAX_FILE_LINES, ...COUNTED_LINES }],
  complexity: [ERROR, MAX_COMPLEXITY],
  "max-params": [ERROR, MAX_PARAMS],
  "max-depth": [ERROR, MAX_DEPTH],
  "max-nested-callbacks": [ERROR, MAX_NESTED_CALLBACKS],
  "no-else-return": [ERROR, { allowElseIf: false }],
  "no-lonely-if": ERROR,
  "no-nested-ternary": ERROR,
  "no-bitwise": ERROR,
  "no-sequences": ERROR,
  "no-param-reassign": [ERROR, { props: true }],
  "no-restricted-syntax": [
    ERROR,
    { selector: `:matches(ClassDeclaration, ClassExpression)[superClass.name=${REACT_BASE_CLASS}]${NOT_AN_ERROR_BOUNDARY}`, message: CLASS_COMPONENT_MESSAGE },
    { selector: `:matches(ClassDeclaration, ClassExpression)[superClass.property.name=${REACT_BASE_CLASS}]${NOT_AN_ERROR_BOUNDARY}`, message: CLASS_COMPONENT_MESSAGE },
  ],
};

const magicNumberRules = {
  "no-magic-numbers": "off",
  "@typescript-eslint/no-magic-numbers": [
    ERROR,
    {
      ignore: ALLOWED_NUMBERS,
      ignoreEnums: true,
      ignoreReadonlyClassProperties: true,
      ignoreTypeIndexes: true,
      ignoreNumericLiteralTypes: true,
    },
  ],
};

const errorHandlingRules = {
  "no-empty": ERROR,
  "preserve-caught-error": [ERROR, { requireCatchParameter: true }],
  "@typescript-eslint/no-floating-promises": [ERROR, { allowForKnownSafeCalls: [NODE_TEST_CALLS] }],
  "@typescript-eslint/no-misused-promises": ERROR,
  "@typescript-eslint/only-throw-error": ERROR,
};

const kegRules = {
  "keg/comment-ticket": ERROR,
  "keg/no-inline-suppression": ERROR,
  "keg/no-bare-timers": ERROR,
  "keg/no-swallowed-catch": ERROR,
  "keg/no-repeated-string": ERROR,
  "keg/no-vague-name": [ERROR, { names: VAGUE_NAMES }],
  "keg/import-boundary": ERROR,
  "keg/restricted-api": ERROR,
  "keg/prefer-path-alias": ERROR,
  "keg/no-barrel-reexport": ERROR,
};

export const conventionRules = {
  ...typeSafetyRules,
  ...importRules,
  ...sizeAndShapeRules,
  ...magicNumberRules,
  ...errorHandlingRules,
  ...kegRules,
};

// Test files state literal inputs and expected values, and nest describe/it callbacks.
// Their test doubles implement async interfaces without awaiting anything, so require-await is off there.
export const testFileRules = {
  "@typescript-eslint/no-magic-numbers": "off",
  "@typescript-eslint/require-await": "off",
  "keg/no-repeated-string": "off",
  "max-lines-per-function": "off",
  "max-nested-callbacks": [ERROR, MAX_NESTED_CALLBACKS_IN_TESTS],
};
