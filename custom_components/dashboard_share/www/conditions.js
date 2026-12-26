// Newer frontends let Home Assistant decide whether a card is visible. Guests get the
// answer from the approved states and templates that they have anyway. Whatever these
// cannot tell stays undecided, and the card stays hidden.
const list = value => value===undefined ? [] : Array.isArray(value) ? value : [value];
const every = values => values.includes(false) ? false : values.includes(undefined) ? undefined : true;
const some = values => values.includes(true) ? true : values.includes(undefined) ? undefined : false;
const not = value => value===undefined ? undefined : !value;
const truth = value => value===undefined ? undefined : String(value).toLowerCase()==="true";
const seconds = value => typeof value!=="object" ? String(value).split(":").reduce((sum,part)=>sum*60+Number(part),0)
  : ((value.days||0)*24+(value.hours||0))*3600+(value.minutes||0)*60+(value.seconds||0);

function value(state, attribute) {
  return attribute===undefined ? state.s : state.a[attribute];
}
function matches(id, node, states) {
  const state = states[id];
  if (!state) return undefined;
  // A value can also be the entity of a helper.
  const wanted = list(node.state).map(entry=>states[entry]?.s ?? entry);
  if (!wanted.includes(value(state,node.attribute))) return false;
  if (node.for===undefined) return true;
  return state.lc ? Date.now()/1000-state.lc>=seconds(node.for) : undefined;
}
function within(id, node, states) {
  if (!states[id] || node.value_template) return undefined;
  const text = value(states[id],node.attribute);
  if ([undefined,null,"unavailable","unknown"].includes(text)) return false;
  const limit = entry => Number(states[entry]?.s ?? entry);
  const [current,above,below] = [Number(text),limit(node.above ?? -Infinity),limit(node.below ?? Infinity)];
  // Core reports an error if one of them is not a number.
  return [current,above,below].some(isNaN) ? undefined : current>above && current<below;
}
export function decide(node, states, evaluate) {
  const each = test => (node.match==="any" ? some : every)(list(node.entity_id).map(id=>test(id,node,states)));
  const parts = () => list(node.conditions).map(part=>decide(part,states,evaluate));
  switch (node.condition) {
    case "and": return every(parts());
    case "or": return some(parts());
    case "not": return not(some(parts()));
    case "state": return each(matches);
    case "numeric_state": return each(within);
    case "template": return truth(evaluate(node.value_template));
    default: return undefined;
  }
}
export function templatesOf(node) {
  return [node.value_template,...list(node.conditions).flatMap(templatesOf)].filter(text=>typeof text==="string");
}
