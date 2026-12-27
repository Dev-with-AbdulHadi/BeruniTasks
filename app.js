const TOKEN_KEY = "access_token";

function gettoken() {return localStorage.getItem(TOKEN_KEY)}
function settoken(token) {localStorage.setItem(TOKEN_KEY,token)}

function getAuthHeaders(extra = {}) {
  const token = gettoken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  };
}

function setAuthenticatedView (isloggedin) {
  const loginSection = document.getElementById("login");
  const tasksSection = document.getElementById("tasks");

  if (loginSection) {loginSection.style.display = isloggedin ? "none" : "block";}
  if (tasksSection) {tasksSection.style.display = isloggedin ? "block": "none" ;}
}

document.getElementById("userform").addEventListener("submit", async function (e) {
  e.preventDefault();

  const name = document.getElementById("username").value;
  const password = document.getElementById("password").value;

  const response = await fetch("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: name, password }),
  });

  if (response.ok) {
    const data = await response.json();
    settoken(data.access_token);
    setAuthenticatedView(true);
    loadtasks();
  } else {
    const data = await response.json();
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "Please check your username and password";
    alert(message);
  }
});

document.getElementById("signup-btn").addEventListener("click", async function () {
  const name = document.getElementById("username").value;
  const password = document.getElementById("password").value;

  const response = await fetch("/auth/signup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: name, password: password }),
  });

  if (!response.ok) {
    const data = await response.json();
    const message =
      typeof data.detail === "string" ? data.detail : "Invalid credentials.";
    alert(message);
    return;
  }

  const loginResponse = await fetch("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: name, password: password }),
  });

  if (loginResponse.ok) {
    const tokenData = await loginResponse.json();
    settoken(tokenData.access_token);
    setAuthenticatedView(true);
    alert("Signed up successfully");
    loadtasks();
  } else {
    const data = await loginResponse.json();
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "Signed up, but automatic login failed.";
    alert(message);
  }
});

function logout () {
  localStorage.removeItem(TOKEN_KEY);
  const tasklist = document.getElementById("task-list");
  if (tasklist) {tasklist.innerHTML = "";}
  setAuthenticatedView(false);
}

const logoutbtn = document.getElementById("logout-btn")
if (logoutbtn) {logoutbtn.addEventListener("click", logout)}

document.addEventListener("DOMContentLoaded", async function () {
  const token = gettoken();
  if (!token) {
    setAuthenticatedView(false);
    return;
  }
  setAuthenticatedView(true);
  await loadtasks();
})

document.getElementById("taskform").addEventListener("submit", async function (e) {
  e.preventDefault();

  const taskTitle = document.getElementById("task-title").value;

  const response = await fetch("/add", {
    method: "POST",
    headers: getAuthHeaders({
      "Content-Type": "application/x-www-form-urlencoded",
    }),
    body: new URLSearchParams({ Title: taskTitle, Completed: "false" }),
  });

  if (response.ok) {
    document.getElementById("task-title").value = "";
    loadtasks();
  }
});

async function loadtasks() {
  const response = await fetch("/tasks", {
    headers: getAuthHeaders(),
  });

  if (response.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    setAuthenticatedView(false);
    return;
  }

  const tasks = await response.json();
  const taskList = document.getElementById("task-list");
  taskList.innerHTML = "";
  const totalCount = document.getElementById("total-count");
  const pendingCount = document.getElementById("pending-count");
  const completedCount = document.getElementById("completed-count");
  const progressBar = document.getElementById("progress-bar");
  const emptyState = document.getElementById("empty-state");

  const completedTasks = tasks.filter((task) =>
    Boolean(task.Completed ?? task[4])
  ).length;

  if (totalCount) {totalCount.textContent = String(tasks.length);}
  if (pendingCount) {pendingCount.textContent = String(tasks.length - completedTasks);}
  if (completedCount) {completedCount.textContent = String(completedTasks);}
  if (progressBar) {
    const progress = tasks.length ? (completedTasks / tasks.length) * 100 : 0;
    progressBar.style.width = `${progress}%`;
  }
  if (emptyState) {emptyState.classList.toggle("visible", tasks.length === 0);}

  tasks.forEach((task) => {
    const taskId = task.id ?? task[0];
    const taskNumber = task.UserTaskNumber ?? task[1];
    const title = task.Title ?? task[3];
    const completed = Boolean(task.Completed ?? task[4]);

    const row = document.createElement("tr");
    const taskNumberCell = document.createElement("td");
    taskNumberCell.textContent = taskNumber;
    row.appendChild(taskNumberCell);

    const titleCell = document.createElement("td");
    titleCell.textContent = title;
    titleCell.className = `task-title${completed ? " completed" : ""}`;
    row.appendChild(titleCell);

    const statusCell = document.createElement("td");
    const statusBadge = document.createElement("span");
    statusBadge.className = `status-badge ${completed ? "completed" : "pending"}`;
    statusBadge.textContent = completed ? "Completed" : "In progress";
    statusCell.appendChild(statusBadge);
    row.appendChild(statusCell);

    const actionCell = document.createElement("td");
    if (!completed) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "icon-button complete";
      button.setAttribute("aria-label", `Mark "${title}" complete`);
      button.textContent = "✓";
      button.addEventListener("click", async function () {
        const res = await fetch(`/complete/${taskId}`, {
          method: "PUT",
          headers: getAuthHeaders(),
        });
        if (res.ok) {loadtasks();}
      });
      actionCell.appendChild(button);
    }

    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "icon-button delete";
    deleteButton.setAttribute("aria-label", `Delete "${title}"`);
    deleteButton.textContent = "×";
    deleteButton.addEventListener("click", async function () {
      await deleteTasks(taskId);
    });

    const deleteCell = document.createElement("td");
    deleteCell.appendChild(deleteButton);

    row.appendChild(actionCell);
    row.appendChild(deleteCell);
    taskList.appendChild(row);
  });
}

async function deleteTasks(task_id) {
  const response = await fetch(`/delete/${task_id}`, {method: "DELETE",headers: getAuthHeaders(),});
  if (response.ok) {
    loadtasks();
  }
}
