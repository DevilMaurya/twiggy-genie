export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";
export type SupportedCity =
  | "Bengaluru"
  | "Chennai"
  | "Delhi"
  | "Hyderabad"
  | "Mumbai"
  | "Pune";

export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export const SUPPORTED_CITIES: SupportedCity[] = [
  "Bengaluru",
  "Chennai",
  "Delhi",
  "Hyderabad",
  "Mumbai",
  "Pune",
];

export const SUPPORTED_DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-Veg" },
];

export const ALLERGEN_OPTIONS = [
  "dairy",
  "egg",
  "gluten",
  "peanut",
  "shellfish",
  "soy",
  "tree_nut",
] as const;

export interface PublicProfile {
  id: string;
  email: string | null;
  name: string;
  diet: DietType;
  allergens: string[];
  default_budget: number;
  city: SupportedCity;
  address: string;
  lat: number;
  lng: number;
  is_eval: boolean;
}

export interface CartRestaurantSummary {
  id: string;
  name: string;
  cuisine: string;
  is_open: boolean;
  open_hours: string;
}

export interface CartItemView {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
}

export interface CartView {
  restaurant: CartRestaurantSummary | null;
  items: CartItemView[];
  subtotal: number;
  delivery_fee: number;
  total_amount: number;
  eta_mins: number;
  user_budget: number;
  over_budget: boolean;
  requires_high_value_confirm: boolean;
}

export interface OrderStreamEvent {
  event_id: number;
  order_id: string;
  status: OrderStatus;
  message: string;
  eta_remaining_mins: number;
  created_at: string;
}

export interface OrderItemView {
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
}

export interface OrderStatusView {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: OrderStatus;
  subtotal: number;
  delivery_fee: number;
  total_amount: number;
  eta_mins: number;
  delivery_address: string;
  items: OrderItemView[];
  timeline: {
    event_id: number;
    status: OrderStatus;
    message: string;
    created_at: string;
  }[];
  created_at: string;
}

export interface ToolTraceVM {
  callId: string;
  toolName: string;
  args: Record<string, unknown>;
  status: "running" | "success" | "error";
  result?: unknown;
  expanded: boolean;
}

export interface ChatMessageVM {
  id: string;
  kind: "user" | "assistant" | "order_status_card";
  content: string;
  toolTraces?: ToolTraceVM[];
  orderEvent?: OrderStreamEvent;
}

export interface ContextSuggestionHint {
  meal_slot: "breakfast" | "lunch" | "snacks" | "dinner" | "late_night";
  weather?: {
    condition: "rainy" | "hot" | "cool" | "mild";
    temp_c: number;
    source: "open_meteo";
  } | null;
  festival?: {
    name: string;
    tags: string[];
  } | null;
  suggested_cuisines: string[];
  reason: string;
  chips: string[];
}

export interface GroupParticipantView {
  id: string;
  display_name: string;
  diet: DietType;
  is_host: boolean;
}

export interface GroupItemView {
  participant_id: string;
  participant_name: string;
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface GroupOrderView {
  group_id: string;
  share_code: string;
  city: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  status: "OPEN" | "LOCKED" | "CHECKED_OUT" | "CANCELLED";
  expires_at: string;
  participants: GroupParticipantView[];
  items: GroupItemView[];
  total_amount: number;
  requires_high_value_confirm: boolean;
}

export interface CatalogRestaurantResult {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  open_hours: string;
  is_open: boolean;
  eta_mins: number;
  matching_dishes: {
    id: string;
    name: string;
    price: number;
    veg_type: string;
    jain_friendly: boolean;
    spice_level: number;
    allergens: string[];
    eta_mins: number;
  }[];
}
