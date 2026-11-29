async function load(name) {
  const response = await fetch(`data/${name}.json`);
  if (!response.ok) throw new Error(`data/${name}.json: ${response.status}`);
  return response.json();
}

const [views, points] = await Promise.all([load("views"), load("points")]);
document.getElementById("date").textContent = views.date;
document.getElementById("objects").textContent = points.id.length;
