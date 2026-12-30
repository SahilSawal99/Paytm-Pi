export type Role = "admin" | "analyst";

export type CurrentUser = {
  id: string;
  email: string;
  role: Role;
};
