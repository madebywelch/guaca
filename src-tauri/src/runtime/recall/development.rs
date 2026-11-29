use super::{contextual_limit, similarity, Model, MODEL_FOLDER, QUERY_PREFIX};
use std::path::Path;

const MATCHES: &[(&str, &str)] = &[
    ("I am lactose intolerant.", "What dessert could I order at the diner?"),
    ("I avoid red-eye flights.", "Which departure should I pick for my trip to Denver?"),
    (
        "Our preschool recital starts at half past six.",
        "When do we need to arrive for the children's performance?",
    ),
    (
        "On road trips I refuse to stay in motels.",
        "Where should I sleep when we drive through Tucson?",
    ),
    ("I buy shoes in a wide fit.", "What size sneakers would work for my feet?"),
    ("Our squash court reservation is for Sunday at 4.", "When are we booked to play racquetball?"),
    ("I transfer the utility payment to Mel.", "Who handles my electricity bill?"),
    ("My greyhound is called Bristle.", "What is the name of the dog I adopted?"),
    ("The spare charger is under the living room sofa.", "Where can I find another power adapter?"),
    ("My physiotherapist is Jordan Evans.", "Who should I talk to about my physical therapy?"),
    ("I want aisle seats only at the cinema.", "Where should I sit when we see a film?"),
    ("The board meets every other Wednesday.", "How often do our directors get together?"),
    ("We buy oat milk for the nursery.", "What dairy replacement do I bring for the daycare?"),
    (
        "For deliveries, use the door by the garage.",
        "Where should I tell the courier to leave my parcel?",
    ),
    (
        "We park in the north ramp when we go downtown.",
        "Which lot should I use for a visit to the city center?",
    ),
    ("I cannot eat food with sesame in it.", "What could I get at the tahini shop?"),
    ("We switched to Amtrak for the Boston trips.", "How do I usually travel to Massachusetts?"),
    (
        "The potluck with the neighbors is planned for May 3.",
        "When are we getting together to share dishes with the people next door?",
    ),
];

const UNRELATED: &[&str] = &[
    "How do I clean my showerhead?",
    "Can we write a haiku about a thunderstorm?",
    "How should I choose between a rake and a leaf blower?",
    "Can I grow tomatoes on a balcony with only three hours of sun?",
    "Why does my score change when I round each number before adding?",
    "What kind of brush should I use to paint miniatures?",
    "How can I tell if my sourdough starter is active?",
    "Which knots should I learn before trying macrame?",
    "How can we make a paper airplane stay in the air longer?",
    "Can I remove rust from a cast iron pan with salt?",
    "How do I change the battery in a smoke alarm?",
    "Could I use my old keyboard with a tablet?",
    "How can I care for the plants on my windowsill?",
    "Can we use vinegar to remove limescale?",
    "What can I make with two cans of chickpeas and an onion?",
    "How do I convert kilometers an hour to meters per second?",
    "Where can I learn the rules of curling?",
    "How do I check the pressure in my car tires?",
    "When should I prune my roses?",
    "Can you explain why I see a rainbow in a soap bubble?",
    "Where can I recycle old batteries?",
    "Should I use a Phillips or flathead screwdriver for this screw?",
    "How do I solve this equation: 4x + 5 = 25?",
    "Can I varnish this picture frame before the stain dries?",
];

fn embed_card(model: &Model, said: &str) -> Vec<u8> {
    model.embed(&format!("{said}\nNoted.\n")).unwrap()
}

fn nearest(model: &Model, cards: &[Vec<u8>], question: &str) -> Vec<(usize, f32)> {
    let query = model.embed(&format!("{QUERY_PREFIX}{question}\n")).unwrap();
    let mut nearest: Vec<_> = cards
        .iter()
        .enumerate()
        .map(|(card, vector)| {
            let distance = query
                .iter()
                .zip(vector)
                .map(|(&a, &b)| (f32::from(a as i8) - f32::from(b as i8)).powi(2))
                .sum::<f32>()
                .sqrt();
            (card, similarity(distance))
        })
        .collect();
    nearest.sort_by(|(_, a), (_, b)| b.total_cmp(a));
    nearest
}

#[test]
fn contextual_selection_scores_on_development_questions() {
    let model = Model::open(&Path::new(env!("CARGO_MANIFEST_DIR")).join(MODEL_FOLDER)).unwrap();
    let mut cards: Vec<_> = MATCHES.iter().map(|(said, _)| embed_card(&model, said)).collect();
    let mut found = 0;
    let mut clean = 0;
    let mut found_alone = 0;
    for (question, expected) in MATCHES
        .iter()
        .enumerate()
        .map(|(card, (_, question))| (*question, Some(card)))
        .chain(UNRELATED.iter().map(|question| (*question, None)))
    {
        let nearest = nearest(&model, &cards, question);
        let picked = contextual_limit(nearest.iter().map(|&(_, score)| score));
        if let Some(expected) = expected {
            found += usize::from(nearest[..picked].iter().any(|&(card, _)| card == expected));
            let (_, score) = nearest.iter().find(|&&(card, _)| card == expected).unwrap();
            found_alone += contextual_limit(std::iter::once(*score));
        } else {
            clean += usize::from(picked == 0);
        }
    }
    println!(
        "development: {found} of {} found, {found_alone} found alone, {clean} of {} clean",
        MATCHES.len(),
        UNRELATED.len()
    );
    assert!(found >= 13, "development questions should find their cards among alternatives");
    assert_eq!(found_alone, MATCHES.len(), "each relevant card should be found on its own");
    assert!(clean >= 22, "unrelated personal questions should leave recall empty");

    let related = cards.len();
    cards.push(embed_card(&model, "Beginner dinghy instruction starts at half past nine."));
    cards.push(embed_card(&model, "The boat club asks participants to wear nonmarking soles."));
    let nearest = nearest(&model, &cards, "When do we go sailing and what shoes should I wear?");
    let picked = contextual_limit(nearest.iter().map(|&(_, score)| score));
    assert_eq!(
        nearest[..picked].iter().filter(|&&(card, _)| card >= related).count(),
        2,
        "a strong match keeps the other relevant card available"
    );
}
